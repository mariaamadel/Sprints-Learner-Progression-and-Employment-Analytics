-- ============================================================================
-- sql_queries.sql - Sprints learner progression and employment analytics
-- Target: SQLite 3 (the database built by src/data_processor.py)
-- Star schema: fact_learner_performance joined to dim_learners, dim_cohorts,
-- dim_dates and dim_assignment_types.
-- ============================================================================

-- ---------------------------------------------------------------------------
-- 1. Cohort health: learners, average readiness and average attendance per
--    cohort. Joins the fact to the cohort dimension.
-- ---------------------------------------------------------------------------
SELECT
    CO.cohort_id,
    CO.city,
    COUNT(*)                        AS learners,
    ROUND(AVG(F.readiness_score), 2) AS avg_readiness,
    ROUND(AVG(F.attendance_rate), 1) AS avg_attendance_pct
FROM fact_learner_performance F
INNER JOIN dim_cohorts CO
        ON CO.cohort_key = F.cohort_key
GROUP BY CO.cohort_id, CO.city
ORDER BY avg_readiness DESC;

-- ---------------------------------------------------------------------------
-- 2. Employer outcomes per cohort: how much of each cohort is actually placed.
--    Only the matched statuses count as a placement.
-- ---------------------------------------------------------------------------
SELECT
    CO.cohort_id,
    COUNT(*)                                                        AS learners,
    SUM(CASE WHEN F.match_status = 'Matched' THEN 1 ELSE 0 END)     AS matched,
    ROUND(100.0 * SUM(CASE WHEN F.match_status = 'Matched' THEN 1 ELSE 0 END) / COUNT(*), 1)
                                                                    AS matched_pct,
    SUM(CASE WHEN F.match_status = 'Dropped Out' THEN 1 ELSE 0 END) AS dropped_out
FROM fact_learner_performance F
INNER JOIN dim_cohorts CO
        ON CO.cohort_key = F.cohort_key
GROUP BY CO.cohort_id
ORDER BY matched_pct DESC;

-- ---------------------------------------------------------------------------
-- 3. Top talent for the hiring partners: the highest readiness scores, with
--    their cohort city and the employer they are matched to.
-- ---------------------------------------------------------------------------
SELECT
    L.learner_id,
    CO.city,
    CO.cohort_id,
    F.readiness_score,
    F.assignment_score,
    F.quiz_score,
    F.match_status,
    COALESCE(F.employer, '-') AS employer
FROM fact_learner_performance F
INNER JOIN dim_learners L  ON L.learner_key  = F.learner_key
INNER JOIN dim_cohorts  CO ON CO.cohort_key  = F.cohort_key
WHERE F.readiness_score >= 90
ORDER BY F.readiness_score DESC, L.learner_id
LIMIT 25;

-- ---------------------------------------------------------------------------
-- 4. Learners at risk of dropping out in the current Cairo and Riyadh cohorts.
--    The risk rule lives in the pipeline (any single weak signal), and the
--    reason is stored on the fact row so it can be reported, not guessed at.
-- ---------------------------------------------------------------------------
SELECT
    L.learner_id,
    CO.cohort_id,
    CO.city,
    ROUND(F.attendance_rate, 1)  AS attendance_pct,
    F.assignment_score,
    F.engagement_minutes,
    ROUND(F.readiness_score, 2)  AS readiness,
    F.risk_reason
FROM fact_learner_performance F
INNER JOIN dim_learners L  ON L.learner_key = F.learner_key
INNER JOIN dim_cohorts  CO ON CO.cohort_key = F.cohort_key
WHERE F.risk_reason IS NOT NULL
  AND CO.city IN ('Cairo', 'Riyadh')
ORDER BY F.readiness_score ASC
LIMIT 50;

-- ---------------------------------------------------------------------------
-- 5. At-risk count per cohort and per risk reason, for the success team's
--    weekly triage. Aggregation over a filtered join.
-- ---------------------------------------------------------------------------
SELECT
    CO.cohort_id,
    COUNT(*)                          AS at_risk,
    ROUND(100.0 * COUNT(*) / (
        SELECT COUNT(*) FROM fact_learner_performance F2
        WHERE F2.cohort_key = CO.cohort_key), 1) AS at_risk_pct,
    ROUND(AVG(F.readiness_score), 2)  AS avg_readiness
FROM fact_learner_performance F
INNER JOIN dim_cohorts CO
        ON CO.cohort_key = F.cohort_key
WHERE F.risk_reason IS NOT NULL
GROUP BY CO.cohort_key, CO.cohort_id
ORDER BY at_risk DESC;

-- ---------------------------------------------------------------------------
-- 6. Study groups: the modulus buckets from the scoring algorithm, with the
--    size and average score of each. Used to balance tutor allocation.
-- ---------------------------------------------------------------------------
SELECT
    F.study_group,
    COUNT(*)                         AS learners,
    ROUND(AVG(F.readiness_score), 2) AS avg_readiness,
    ROUND(MIN(F.readiness_score), 2) AS min_readiness,
    ROUND(MAX(F.readiness_score), 2) AS max_readiness
FROM fact_learner_performance F
GROUP BY F.study_group
ORDER BY F.study_group;

-- ---------------------------------------------------------------------------
-- 7. The score band distribution: how many learners sit in each 10-point band,
--    for the executive view of cohort quality.
-- ---------------------------------------------------------------------------
SELECT
    CAST(F.readiness_score / 10 AS INTEGER) * 10 AS score_band,
    COUNT(*)                                     AS learners,
    ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM fact_learner_performance), 1)
                                                 AS pct_of_learners
FROM fact_learner_performance F
GROUP BY score_band
ORDER BY score_band DESC;

-- ---------------------------------------------------------------------------
-- 8. Referential integrity check: the fact must have no orphan rows. Returns
--    0 on a healthy load, which is what the acceptance criteria require.
-- ---------------------------------------------------------------------------
SELECT
    (SELECT COUNT(*) FROM fact_learner_performance F
       LEFT JOIN dim_learners L ON L.learner_key = F.learner_key
      WHERE L.learner_key IS NULL)                                  AS orphan_learners,
    (SELECT COUNT(*) FROM fact_learner_performance F
       LEFT JOIN dim_cohorts C ON C.cohort_key = F.cohort_key
      WHERE C.cohort_key IS NULL)                                   AS orphan_cohorts,
    (SELECT COUNT(*) FROM fact_learner_performance F
       LEFT JOIN dim_dates D ON D.date_key = F.date_key
      WHERE D.date_key IS NULL)                                     AS orphan_dates;
