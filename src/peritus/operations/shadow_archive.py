"""Fixed original shadow packet transport on the existing private object path."""

from peritus.execution.shadow_publication import FILES,verify_publication
from peritus.operations import job_archive


async def archive_pending(pool,settings,limit):
    return await job_archive.packet_pending(pool,settings,limit,"shadow")



def restore_plan(conn,book_id,name):
    if name not in FILES:raise ValueError('Unknown original shadow packet file')
    publication=conn.execute('SELECT * FROM shadow_publication WHERE book_id=%s',(book_id,)).fetchone()
    if not publication:raise ValueError('No original shadow publication')
    verify_publication(publication)
    row=conn.execute('SELECT * FROM shadow_artifact WHERE book_id=%s AND name=%s',(book_id,name)).fetchone()
    expected=publication['files'][name];relative='evaluation/shadow/'+str(book_id)+'/'+name
    if (not row or row['relative_path']!=relative or any(row[k]!=expected[k] for k in ('sha256','byte_size'))
        or row['remote_key']!=job_archive.PREFIX+expected['sha256'] or row['verified_remote_at'] is None):
        raise ValueError('No verified original shadow archive')
    return {k:row[k] for k in ('sha256','byte_size','remote_key','verified_remote_at')}|{'relative_path':relative}
