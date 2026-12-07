-- Live row counts for every table in `public`, as one JSON object.
--
-- Shared by ops/backup.sh (writes the manifest) and ops/restore_drill.sh
-- (asserts against it), so the two can never count differently.
--
-- A live count, not `pg_class.reltuples`: reltuples is an estimate maintained
-- by ANALYZE, and §9.9's drill "asserts the row counts" — an estimate cannot
-- be asserted. `query_to_xml` is how a count is taken per table without
-- generating SQL in the shell.
SELECT coalesce(json_object_agg(table_name, n ORDER BY table_name), '{}'::json)
FROM (
  SELECT c.relname AS table_name,
         (xpath('/row/c/text()',
                query_to_xml(format('SELECT count(*) AS c FROM public.%I', c.relname),
                             false, true, '')))[1]::text::bigint AS n
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname = 'public' AND c.relkind = 'r'
) t;
