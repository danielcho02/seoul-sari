BEGIN READ ONLY;

SELECT
    count(*) AS total,
    count(geom) AS has_geometry,
    count(beop_cd10) AS has_beop_code,
    count(*) FILTER (
        WHERE geom IS NOT NULL
          AND beop_cd10 IS NOT NULL
    ) AS has_both
FROM apt_complex
WHERE status = 'no_jibun';

SELECT
    apt_cd,
    name,
    sgg_name,
    emd_name,
    address
FROM apt_complex
WHERE status = 'no_jibun'
ORDER BY apt_cd
LIMIT 20;

ROLLBACK;
