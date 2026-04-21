"""
DependencyService — builds a directed FK graph and performs topological sorting
using Kahn's algorithm to produce ordered execution layers.

Usage:
    svc = DependencyService(mysql_connector)
    layers = svc.compute_layers(selected_tables)
    # layers = [[table_a, table_b], [table_c], [table_d, table_e]]
    # Each inner list is safe to migrate together; earlier lists must go first.

    cycles = svc.detected_cycles  # list of cycle strings for logging
"""
from __future__ import annotations

from collections import defaultdict, deque
from typing import TYPE_CHECKING

from app.database.base_connector import BaseConnector
from app.utils.logger import logger

if TYPE_CHECKING:
    from app.services.laravel_migration_parser import LaravelMigration


class DependencyService:
    """
    Builds a directed FK dependency graph and groups tables into
    parallel-safe execution layers using Kahn's topological sort.
    """

    def __init__(self, connector: BaseConnector) -> None:
        self._connector = connector
        self._graph: dict[str, set[str]] = {}          # child → {parents}
        self._reverse: dict[str, set[str]] = {}        # parent → {children}
        self.detected_cycles: list[str] = []

    # ------------------------------------------------------------------
    # Graph construction
    # ------------------------------------------------------------------

    def build_graph(self, tables: list[str]) -> None:
        """
        Fetch FK metadata for every table in *tables* and build the
        dependency graph using a single bulk query.

        An edge  A → B  means "A depends on B" (B must be migrated first).
        """
        self._graph = {t: set() for t in tables}
        self._reverse = {t: set() for t in tables}
        tables_set = set(tables)
        self.detected_cycles = []

        # Use bulk query if available (MySQLConnector) — avoids 150+ round-trips
        # and eliminates the per-table silent-failure risk of a loop.
        if hasattr(self._connector, "get_all_foreign_keys"):
            try:
                all_fks = self._connector.get_all_foreign_keys(tables)
            except Exception as exc:
                logger.warning(f"Bulk FK fetch failed ({exc}); falling back to per-table queries.")
                all_fks = None
        else:
            all_fks = None

        if all_fks is not None:
            edge_count = 0
            for fk in all_fks:
                child  = fk.get("from_table")
                parent = fk.get("referenced_table")
                if not child or not parent:
                    continue
                if child not in tables_set or parent not in tables_set:
                    continue
                if parent == child:
                    continue
                self._graph[child].add(parent)
                self._reverse[parent].add(child)
                edge_count += 1
            logger.info(f"FK graph (bulk): {edge_count} dependency edges across {len(tables)} tables.")
        else:
            # Fallback: per-table loop (PostgreSQL or bulk query unavailable)
            edge_count = 0
            for table in tables:
                try:
                    fks = self._connector.get_foreign_keys(table)
                except Exception as exc:
                    logger.warning(f"Could not fetch FK for '{table}': {exc}")
                    continue

                for fk in fks:
                    parent = fk.get("referenced_table")
                    if not parent or parent not in tables_set:
                        continue   # dependency outside selected scope — ignore
                    self._graph[table].add(parent)
                    self._reverse[parent].add(table)
                    edge_count += 1
            logger.info(f"FK graph (per-table): {edge_count} dependency edges across {len(tables)} tables.")

    # ------------------------------------------------------------------
    # Topological sort — Kahn's algorithm
    # ------------------------------------------------------------------

    def build_graph_from_migrations(
        self,
        tables: list[str],
        migrations: "list[LaravelMigration]",
    ) -> None:
        """
        Build the dependency graph from parsed Laravel migration files instead
        of querying live DB FK constraints.  Migrations are the ground truth for
        table relationships in a Laravel app.
        """
        tables_set = set(tables)
        self._graph = {t: set() for t in tables}
        self._reverse = {t: set() for t in tables}
        self.detected_cycles = []

        for migration in migrations:
            child_table = migration.table_name
            if not child_table or child_table not in tables_set:
                continue
            for fk in migration.foreign_keys:
                parent_table = fk.referenced_table
                if parent_table not in tables_set or parent_table == child_table:
                    continue
                self._graph[child_table].add(parent_table)
                self._reverse[parent_table].add(child_table)

        total_fks = sum(len(v) for v in self._graph.values())
        logger.debug(
            f"Migration-based FK graph: {total_fks} dependency edges across {len(tables)} tables."
        )

    def build_combined_graph(
        self,
        tables: list[str],
        migrations: "list[LaravelMigration]",
    ) -> tuple[int, int]:
        """
        Build the dependency graph by MERGING two FK sources:
          1. Live DB FK constraints (queried from the source database)
          2. Laravel migration file FK declarations

        Edges from both sources are unioned — whichever source knows about a
        relationship, it is honoured.  This gives the most complete picture and
        is the safest strategy for correct pump ordering.

        Returns (db_edges, migration_edges) counts for logging.
        """
        tables_set = set(tables)
        self._graph = {t: set() for t in tables}
        self._reverse = {t: set() for t in tables}
        self.detected_cycles = []

        db_edges = 0
        # Source 1: live DB FK constraints
        for table in tables:
            try:
                fks = self._connector.get_foreign_keys(table)
            except Exception as exc:
                logger.warning(f"Could not fetch FK for '{table}': {exc}")
                continue
            for fk in fks:
                parent = fk.get("referenced_table")
                if not parent or parent not in tables_set or parent == table:
                    continue
                if parent not in self._graph[table]:
                    self._graph[table].add(parent)
                    self._reverse[parent].add(table)
                    db_edges += 1

        migration_edges = 0
        # Source 2: Laravel migration file FK declarations (additive)
        for migration in migrations:
            child_table = migration.table_name
            if not child_table or child_table not in tables_set:
                continue
            for fk in migration.foreign_keys:
                parent_table = fk.referenced_table
                if parent_table not in tables_set or parent_table == child_table:
                    continue
                if parent_table not in self._graph[child_table]:
                    self._graph[child_table].add(parent_table)
                    self._reverse[parent_table].add(child_table)
                    migration_edges += 1

        return db_edges, migration_edges

    def compute_layers_from_migrations(
        self,
        tables: list[str],
        migrations: "list[LaravelMigration]",
    ) -> list[list[str]]:
        """
        Build the dependency graph from *migrations* and return execution layers
        (same shape as ``compute_layers``).
        """
        self.build_graph_from_migrations(tables, migrations)
        return self._run_kahn(tables)

    def compute_layers_combined(
        self,
        tables: list[str],
        migrations: "list[LaravelMigration]",
    ) -> tuple[list[list[str]], int, int]:
        """
        Merge live DB FK constraints with Laravel migration FK declarations,
        then return execution layers.

        Returns (layers, db_edges, migration_edges) so the caller can log
        exactly how many relationships came from each source.
        """
        db_edges, migration_edges = self.build_combined_graph(tables, migrations)
        layers = self._run_kahn(tables)
        return layers, db_edges, migration_edges

    def compute_layers(self, tables: list[str]) -> list[list[str]]:
        self.build_graph(tables)
        return self._run_kahn(tables)

    def _run_kahn(self, tables: list[str]) -> list[list[str]]:
        """
        Run Kahn's topological sort on the already-built graph.
        Returns tables grouped into execution layers.
        Layer 0 has no dependencies; each subsequent layer only depends
        on tables in earlier layers.
        """

        # in-degree = number of parents each table has (within scope)
        in_degree: dict[str, int] = {t: len(self._graph[t]) for t in tables}

        queue: deque[str] = deque(t for t in tables if in_degree[t] == 0)
        layers: list[list[str]] = []
        visited: set[str] = set()

        while queue:
            layer: list[str] = []
            next_queue: deque[str] = deque()

            # Drain current zero-in-degree queue into one layer
            while queue:
                node = queue.popleft()
                visited.add(node)
                layer.append(node)
                for child in self._reverse.get(node, set()):
                    if child in visited:
                        continue
                    in_degree[child] -= 1
                    if in_degree[child] == 0:
                        next_queue.append(child)

            if layer:
                layers.append(sorted(layer))
            queue = next_queue

        # Any unvisited nodes are part of a cycle or downstream of one.
        # Rather than dumping them all into one alphabetical layer (which would
        # violate parent-before-child ordering within the group), we run
        # SCC-aware ordering: find genuine cycles with Tarjan's algorithm,
        # collapse each cycle into a virtual node, then topologically sort the
        # resulting condensed DAG so that non-cyclic tables downstream of a
        # cycle are still ordered correctly relative to each other.
        cyclic = [t for t in tables if t not in visited]
        if cyclic:
            extra_layers = self._order_cyclic_group(cyclic)
            layers.extend(extra_layers)

        return layers

    # ------------------------------------------------------------------
    # SCC-aware ordering helpers
    # ------------------------------------------------------------------

    def _find_sccs(self, tables: list[str]) -> list[list[str]]:
        """
        Run Tarjan's SCC algorithm on the subgraph induced by *tables*.
        Returns a list of SCCs, each SCC is a list of table names.
        SCCs are returned in reverse topological order (deepest dependency first).
        """
        tables_set = set(tables)
        index_counter = [0]
        stack: list[str] = []
        on_stack: set[str] = set()
        index: dict[str, int] = {}
        lowlink: dict[str, int] = {}
        sccs: list[list[str]] = []

        def strongconnect(v: str) -> None:
            index[v] = index_counter[0]
            lowlink[v] = index_counter[0]
            index_counter[0] += 1
            stack.append(v)
            on_stack.add(v)

            for w in self._graph.get(v, set()):
                if w not in tables_set:
                    continue
                if w not in index:
                    strongconnect(w)
                    lowlink[v] = min(lowlink[v], lowlink[w])
                elif w in on_stack:
                    lowlink[v] = min(lowlink[v], index[w])

            if lowlink[v] == index[v]:
                scc: list[str] = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    scc.append(w)
                    if w == v:
                        break
                sccs.append(scc)

        for t in tables:
            if t not in index:
                strongconnect(t)

        return sccs

    def _order_cyclic_group(self, tables: list[str]) -> list[list[str]]:
        """
        Given a set of tables that could not be scheduled by the initial
        Kahn's pass (because of cycles among them or dependencies on cyclic
        tables), produce correctly-ordered layers by:

        1. Finding all SCCs with Tarjan's algorithm.
        2. Building a condensed DAG where each SCC is a single virtual node.
        3. Running Kahn's topological sort on the condensed DAG.
        4. Expanding each virtual node back to a sorted list of table names.

        Tables in a genuine cycle (SCC size > 1) appear together in one layer
        and are logged as true circular dependencies. Tables outside a cycle
        are sorted relative to each other respecting their own FK edges.
        """
        sccs = self._find_sccs(tables)

        # Map every table to its SCC id (index in sccs list)
        table_to_scc: dict[str, int] = {}
        for scc_id, scc in enumerate(sccs):
            for t in scc:
                table_to_scc[t] = scc_id

        num_sccs = len(sccs)

        # Build condensed DAG adjacency (scc_id → set of scc_ids it depends on)
        condensed_graph: dict[int, set[int]] = {i: set() for i in range(num_sccs)}
        condensed_reverse: dict[int, set[int]] = {i: set() for i in range(num_sccs)}
        for table in tables:
            src_scc = table_to_scc[table]
            for parent in self._graph.get(table, set()):
                if parent not in table_to_scc:
                    continue  # dependency on table outside this group
                dst_scc = table_to_scc[parent]
                if src_scc == dst_scc:
                    continue  # same SCC — internal edge
                if dst_scc not in condensed_graph[src_scc]:
                    condensed_graph[src_scc].add(dst_scc)
                    condensed_reverse[dst_scc].add(src_scc)

        # Kahn's sort on condensed DAG
        in_degree: dict[int, int] = {i: len(condensed_graph[i]) for i in range(num_sccs)}
        queue: deque[int] = deque(i for i in range(num_sccs) if in_degree[i] == 0)
        scc_layers: list[list[int]] = []
        visited_sccs: set[int] = set()

        while queue:
            layer_sccs: list[int] = []
            next_queue: deque[int] = deque()
            while queue:
                node = queue.popleft()
                visited_sccs.add(node)
                layer_sccs.append(node)
                for child_scc in condensed_reverse.get(node, set()):
                    if child_scc in visited_sccs:
                        continue
                    in_degree[child_scc] -= 1
                    if in_degree[child_scc] == 0:
                        next_queue.append(child_scc)
            if layer_sccs:
                scc_layers.append(layer_sccs)
            queue = next_queue

        # Remaining SCCs (true unresolvable cycles between SCCs — rare) appended last
        remaining = [i for i in range(num_sccs) if i not in visited_sccs]
        if remaining:
            scc_layers.append(remaining)

        # Expand SCC layers back to table layers, log true cycles
        result_layers: list[list[str]] = []
        for layer_scc_ids in scc_layers:
            layer_tables: list[str] = []
            for scc_id in layer_scc_ids:
                scc_members = sorted(sccs[scc_id])
                layer_tables.extend(scc_members)
                if len(sccs[scc_id]) > 1:
                    cycle_msg = (
                        f"True circular dependency (irreducible cycle): "
                        f"{', '.join(scc_members)}. "
                        "FK constraints will be disabled for these tables."
                    )
                    logger.warning(cycle_msg)
                    self.detected_cycles.append(cycle_msg)
            result_layers.append(sorted(layer_tables))

        return result_layers

    # ------------------------------------------------------------------
    # Introspection helpers
    # ------------------------------------------------------------------

    def get_table_layer_map(self, tables: list[str]) -> dict[str, int]:
        """Return a mapping of table_name → layer_index."""
        layers = self.compute_layers(tables)
        result: dict[str, int] = {}
        for layer_idx, layer_tables in enumerate(layers):
            for t in layer_tables:
                result[t] = layer_idx
        return result

    def get_dependencies(self, table: str) -> set[str]:
        """Return direct parents (tables that *table* depends on)."""
        return self._graph.get(table, set())

    def get_dependents(self, table: str) -> set[str]:
        """Return direct children (tables that depend on *table*)."""
        return self._reverse.get(table, set())
