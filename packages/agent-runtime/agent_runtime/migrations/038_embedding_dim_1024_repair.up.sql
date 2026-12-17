-- v38: 修正 v37 在「VECTOR_DIM=1024 但迁移阶段 embedder 默认 512」场景下的空操作。
--
-- v37 已在生产 stamp，但其 {{vector_dim}} 被 runner 误解析为 512，列并未真正升级。
-- 本迁移采用部署级 VECTOR_DIM 修正后的 runner，再把仍是旧维度的列统一到 1024。
-- 与 v37 一样：非向量列与所有行保留，仅把无法等价转换的旧向量置空。

DO $$
DECLARE
    target_dim constant integer := {{vector_dim}};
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
              AND a.atttypmod <> target_dim
        ) THEN
            EXECUTE format(
                'ALTER TABLE %s ALTER COLUMN embedding TYPE vector(%s) USING NULL::vector',
                to_regclass(format('public.%I', table_name))::text, target_dim
            );
        END IF;
    END LOOP;
END $$;
