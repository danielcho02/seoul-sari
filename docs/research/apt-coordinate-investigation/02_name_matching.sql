BEGIN READ ONLY;

WITH apt_names AS (
    SELECT a.*, m.method,
           CASE WHEN m.method = 'strip_suffix'
                THEN regexp_replace(
                    m.cleaned, U&'\C544\D30C\D2B8$', ''
                )
                ELSE m.cleaned
           END AS name_key
    FROM apt_complex a
    CROSS JOIN LATERAL (
        SELECT method,
               regexp_replace(
                   lower(btrim(a.name)),
                   '[[:space:]]+', '', 'g'
               ) AS cleaned
        FROM (VALUES
            ('space_only'),
            ('strip_suffix')
        ) AS methods(method)
    ) m
    WHERE a.beop_cd10 IS NOT NULL
),
apt_unique AS (
    SELECT *,
           count(*) OVER (
               PARTITION BY method, beop_cd10, name_key
           ) AS name_count
    FROM apt_names
    WHERE name_key <> ''
),
building_names AS (
    SELECT b.*, m.method,
           CASE WHEN m.method = 'strip_suffix'
                THEN regexp_replace(
                    m.cleaned, U&'\C544\D30C\D2B8$', ''
                )
                ELSE m.cleaned
           END AS name_key
    FROM building b
    CROSS JOIN LATERAL (
        SELECT method,
               regexp_replace(
                   lower(btrim(b.display_name)),
                   '[[:space:]]+', '', 'g'
               ) AS cleaned
        FROM (VALUES
            ('space_only'),
            ('strip_suffix')
        ) AS methods(method)
    ) m
    WHERE b.building_key LIKE '%-apt'
),
building_unique AS (
    SELECT *,
           count(*) OVER (
               PARTITION BY method, beop_cd10, name_key
           ) AS name_count
    FROM building_names
    WHERE name_key <> ''
),
pairs AS (
    SELECT b.method,
           b.geom AS existing_geom,
           a.geom AS candidate_geom,
           a.status,
           (
               a.san = b.san
               AND a.main_no = b.main_no
               AND a.sub_no = b.sub_no
           ) AS same_jibun,
           EXISTS (
               SELECT 1
               FROM adm_beop_map bm
               JOIN adm_dong d USING (adm_cd10)
               WHERE bm.beop_cd10 = b.beop_cd10
                 AND ST_Intersects(d.geom, a.geom)
           ) AS inside_boundary
    FROM building_unique b
    JOIN apt_unique a
      ON a.method = b.method
     AND a.beop_cd10 = b.beop_cd10
     AND a.name_key = b.name_key
    WHERE a.name_count = 1
      AND b.name_count = 1
      AND a.geom IS NOT NULL
      AND a.status IN ('ok', 'no_jibun')
)
SELECT
    method,
    count(*) FILTER (
        WHERE existing_geom IS NOT NULL
    ) AS control_count,
    count(*) FILTER (
        WHERE existing_geom IS NOT NULL
          AND ST_DWithin(
              existing_geom::geography,
              candidate_geom::geography, 50
          )
    ) AS control_within_50m,
    count(*) FILTER (
        WHERE existing_geom IS NOT NULL
          AND same_jibun IS TRUE
    ) AS control_same_jibun,
    count(*) FILTER (
        WHERE existing_geom IS NOT NULL
          AND same_jibun IS FALSE
    ) AS control_diff_jibun,
    count(*) FILTER (
        WHERE existing_geom IS NULL
    ) AS new_candidates,
    count(*) FILTER (
        WHERE existing_geom IS NULL
          AND inside_boundary
    ) AS new_inside_boundary,
    count(*) FILTER (
        WHERE existing_geom IS NULL
          AND inside_boundary
          AND status = 'no_jibun'
    ) AS new_no_jibun
FROM pairs
GROUP BY method
ORDER BY method;

ROLLBACK;
