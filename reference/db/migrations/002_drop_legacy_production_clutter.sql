-- Remove tables left behind by the early benchmark-profile layer.
-- TencentDB-owned dial-test tables are auto-recreated by the provider and are not managed here.

DROP TABLE IF EXISTS public."benchmark_result";
DROP TABLE IF EXISTS public."benchmark_profile";
