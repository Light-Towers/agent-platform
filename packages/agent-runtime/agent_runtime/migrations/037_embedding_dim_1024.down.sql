-- v37 rollback：把列维度恢复为历史 512。
-- 注意：1024 维向量同样无法无损转回 512，回滚也会清空向量；
-- 只保留行与非向量列，不恢复历史语义。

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
