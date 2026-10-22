-- SOL/SQN v2: future combined holdout/shadow after full 21-day calibration.
-- Existing fixed-date reservations, disclosure guards, grants and zero-capital
-- controls remain unchanged. This reservation does not establish shadow fills.
CREATE OR REPLACE FUNCTION guard_finalist_commitment() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE batch research_batch; variant strategy_variant; expected_begin timestamptz; expected_end timestamptz;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN
        RAISE EXCEPTION 'Disclosure guards require read committed isolation';
    END IF;
    PERFORM pg_advisory_xact_lock(71933509);
    SELECT * INTO STRICT batch FROM research_batch WHERE id=NEW.batch_id;
    SELECT * INTO STRICT variant FROM strategy_variant WHERE id=NEW.variant_id;
    IF variant.idea_id<>batch.idea_id OR variant.legacy OR variant.config_hash<>NEW.config_hash
        OR batch.policy_hash<>NEW.policy_hash
        OR coalesce(variant.config->>'kind','') NOT IN ('portfolio_replay','replay_study')
        OR (variant.config->>'kind'='replay_study' AND
            coalesce(variant.config->>'selection_role','') NOT IN ('candidate','shorter_lookback','longer_lookback'))
        OR NOT EXISTS(SELECT FROM strategy_trial WHERE batch_id=NEW.batch_id AND variant_id=NEW.variant_id)
        OR NOT EXISTS(SELECT FROM research_run run WHERE run.id=NEW.source_run_id
            AND run.batch_id=NEW.batch_id AND run.state='completed' AND run.source_hash=NEW.source_hash
            AND (run.variant_id=NEW.variant_id OR EXISTS(SELECT FROM research_run_reference ref
                WHERE ref.run_id=run.id AND ref.variant_id=NEW.variant_id)))
        OR (SELECT count(*) FROM research_artifact WHERE run_id=NEW.source_run_id)<>7
        OR NOT EXISTS(SELECT FROM research_artifact WHERE run_id=NEW.source_run_id AND name='source.tar.gz'
            AND sha256=NEW.source_hash AND relative_path=NEW.relative_path) THEN
        RAISE EXCEPTION 'Finalist requires a counted, computed candidate in the same batch';
    END IF;
    IF TG_TABLE_NAME='validation_commitment' THEN
        expected_begin=batch.development_end; expected_end=batch.validation_end;
    ELSE
        IF batch.policy->>'version'='sol-sqn-v2' AND variant.config->>'cost_model'='native_sol_rank_budget_v2' THEN
            IF clock_timestamp()<batch.validation_end OR NEW.begins_at<batch.validation_end
                OR NEW.begins_at<>date_trunc('day',NEW.begins_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'
                OR NEW.ends_at<>NEW.begins_at+interval '3 days' THEN
                RAISE EXCEPTION 'Combined shadow requires post-validation calibration and three full future UTC days';
            END IF;
            expected_begin=NEW.begins_at; expected_end=NEW.begins_at+interval '3 days';
        ELSE
            expected_begin=batch.validation_end; expected_end=batch.holdout_end;
        END IF;
    END IF;
    IF NEW.begins_at<>expected_begin OR NEW.ends_at<>expected_end
        OR clock_timestamp()>=NEW.begins_at THEN
        RAISE EXCEPTION 'Finalist must commit before its exact future holdout window (validation uses its own seven-day window)';
    END IF;
    IF EXISTS(SELECT FROM research_disclosure WHERE begins_at<NEW.ends_at AND ends_at>NEW.begins_at) THEN
        RAISE EXCEPTION 'Previously disclosed or consumed dates cannot become untouched evidence';
    END IF;
    NEW.committed_at=clock_timestamp();
    IF NEW.committed_at>=NEW.begins_at THEN
        RAISE EXCEPTION 'Finalist must commit before its exact future holdout window (validation uses its own seven-day window)';
    END IF;
    RETURN NEW;
END $$;

