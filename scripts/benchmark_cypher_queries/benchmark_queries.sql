-- scripts/benchmark-queries.sql
-- МОДЕЛЬ PoC (ARCH-17..19): метки :Service/:Contract/:Database/:Topic нужны только для
-- бенчмарка AGE в Фазе 0. Целевая модель графа для DAL - docs/architecture/data-model.md (ARCH-68).
LOAD 'age';
SET search_path = ag_catalog, '$user', public;

-- Запрос 1: Blast Radius
EXPLAIN (ANALYZE, BUFFERS, TIMING)
SELECT * FROM cypher('archon_graph', $$
                                         MATCH (c:Contract {id: 'c-create-invoice'})<-[:CONSUMES]-(consumer:Service)
    RETURN consumer.id, consumer.name, consumer.lang
                         $$) as (consumer_id agtype, consumer_name agtype, lang agtype);

-- Запрос 2: Поиск циклических зависимостей
EXPLAIN (ANALYZE, BUFFERS, TIMING)
SELECT * FROM cypher('archon_graph', $$
                                         MATCH path = (a:Service)-[:DEPENDS_ON*2..5]->(a)
    RETURN relationships(path)
    $$) as (cycles agtype);

-- Запрос 3: Поиск неиспользуемых контрактов
EXPLAIN (ANALYZE, BUFFERS, TIMING)
SELECT * FROM cypher('archon_graph', $$
    MATCH (s:Service)-[:EXPOSES]->(c:Contract)
    OPTIONAL MATCH (consumer:Service)-[:CONSUMES]->(c)
    WHERE consumer IS NULL
    RETURN s.id, c.id, c.path
                         $$) as (service_id agtype, contract_id agtype, path agtype);
