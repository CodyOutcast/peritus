-- Original locally appended Sender tip, frozen before quote I/O. Zero preserves
-- historical order JSON/digests. The existing permanent operation trigger
-- prohibits update/delete/truncate; no service/grant or send authority is added.
ALTER TABLE jupiter_build_operation ADD COLUMN sender_tip_lamports numeric NOT NULL DEFAULT 0
 CHECK(sender_tip_lamports=trunc(sender_tip_lamports)
   AND (sender_tip_lamports=0 OR sender_tip_lamports BETWEEN 5000 AND 100000000));
