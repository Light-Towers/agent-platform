-- v37: 统一 pgvector 列维度到当前 embedder 口径（在线 API = 1024）。
--
-- 存量库在 v1 baseline 被 stamp 后未重跑，6 张向量表仍是历史 512 维；
-- 新库 baseline 已用 {{vector_dim}} 建为当前维度，本迁移对已是目标维度的列为空操作。
--
-- 512 维向量无法无损等价转换为 1024 维；因此只转换列类型并把旧向量置空，
-- 行本身与非向量列全部保留，后续由各自写入路径按新维度重建 embedding。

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
