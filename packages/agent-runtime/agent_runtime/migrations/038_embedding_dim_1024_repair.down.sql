-- v38 rollback：与 v37 down 同口径，恢复到历史 512 维并清空向量。

DO $$
DECLARE
    table_name text;
    target_tables text[] := ARRAY[
        'chunks', 'memories', 'semantic_cache',
        'sql_ddl', 'sql_docs', 'sql_examples'
    ];
BEGIN
    FOREACH table_name IN ARRAY target_tables LOOP
        IF EXISTS (
            SELECT 1
            FROM pg_attribute a
            JOIN pg_class c ON c.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relname = table_name
              AND a.attname = 'embedding'
              AND a.atttypid = to_regtype('vector')
              AND a.atttypmod <> 512
        ) THEN
            EXECUTE format(
                'ALTER TABLE %s ALTER COLUMN embedding TYPE vector(512) USING NULL::vector',
                to_regclass(format('public.%I', table_name))::text
            );
        END IF;
    END LOOP;
END $$;
