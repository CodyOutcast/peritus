"""One original observer chain for reviewed shadow and executor quotes."""
from datetime import datetime,timezone
import uuid

from peritus.execution import acceptance,probe,program_probe,simulate,final_simulate,shadow
from peritus.execution.instructions import Limits
from peritus.data.rpc import RPCError
from peritus.operations.jupiter_requests import JupiterDeferred


async def observe(fence,pool,settings,source_hash,configuration,operation_id,client=None,*,modeled=False):
    async with pool.connection() as conn:
        row=await (await conn.execute('SELECT * FROM execution_semantics_review WHERE source_hash=%s ORDER BY revision DESC LIMIT 1',
            (source_hash,))).fetchone()
        if row is None:return {'modeled_only':True} if modeled else None
        review=acceptance.original_review(row)
        if (review.admission!='enabled' or review.expires_at<=datetime.now(timezone.utc)
            or review.verifier_hash!=acceptance.verifier_identity(settings.config_file.parent)):return None
        request=await (await conn.execute("SELECT id FROM jupiter_request WHERE operation_id=%s AND state='succeeded' ORDER BY attempt LIMIT 1",
            (operation_id,))).fetchone()
    if request is None:return None
    spec=shadow.specification(configuration);fee=spec.network_fee_lamports
    limits=Limits(1400000,fee,spec.account_rent_lamports)
    try:
        await fence.check();core=await probe.run(pool,settings,request['id'],limits,client=client)
        if core['state']!='completed':return None
        await fence.check();code=await program_probe.run(pool,settings,uuid.UUID(core['id']),review.program_deployments,client=client)
        if code['state']!='completed':return None
        await fence.check();measurement=await simulate.run(pool,settings,uuid.UUID(core['id']),fee,client=client)
        if measurement['state']!='completed':return None
        await fence.check();final=await final_simulate.run(pool,settings,uuid.UUID(measurement['id']),fee,
            client=client,semantics_review_hash=review.digest)
        if final['state']!='completed':return None
        await fence.check();receipt=await acceptance.record(pool,settings.config_file.parent,uuid.UUID(final['id']),uuid.UUID(code['id']),review.digest)
        return receipt if receipt['report']['technically_verified'] else None
    except (ValueError,RPCError,JupiterDeferred):return None
