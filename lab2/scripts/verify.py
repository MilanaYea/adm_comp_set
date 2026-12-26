#!/usr/bin/env python3
"""Behavioral integration test; stops only this Compose project's current primary.
Default: read-only readiness. --scenario: writes own ha_lab rows, kills primary,
rejoins it, and recreates project containers without removing any volumes.
"""
import argparse, datetime, json, pathlib, subprocess, time, uuid
ROOT = pathlib.Path(__file__).resolve().parent.parent
NODES = ('pg1', 'pg2')
RUN = ROOT / 'evidence' / 'runs' / datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
RUN.mkdir(parents=True, exist_ok=True)
LOG = (RUN / 'transcript.txt').open('w', buffering=1)
def log(s):
    print(s, flush=True); LOG.write(s+'\n')
def cmd(args, ok=True):
    p = subprocess.run(['docker','compose',*args], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
    if ok and p.returncode:
        raise RuntimeError(f'{args}: {p.stdout}')
    return p

def sql(node, query, host='127.0.0.1', ok=True):
    # Password expands only inside the container; never logs env or rendered Compose.
    return cmd(['exec','-T',node,'sh','-c',
        'export PGPASSWORD="$PATRONI_SUPERUSER_PASSWORD" PGCONNECT_TIMEOUT=2; exec psql -X -At -v ON_ERROR_STOP=1 -U postgres -d postgres -h "$1" -c "$2"',
        '_',host,query],ok)
def value(node,q,host='127.0.0.1'):
    return sql(node,q,host).stdout.strip()
def api(node,path):
    return cmd(['exec','-T',node,'curl','-fsS','--max-time','2','http://localhost:8008/'+path],False)
def wait(label,fn,seconds=120):
    start=time.monotonic(); last=None
    while time.monotonic()-start < seconds:
        try:
            v=fn()
            if v:
                log(f'PASS {label} ({time.monotonic()-start:.3f}s)'); return v
        except (RuntimeError, ValueError, json.JSONDecodeError) as e: last=str(e)
        time.sleep(1)
    raise RuntimeError(f'TIMEOUT {label}: {last}')
def roles():
    d={n:value(n,'select pg_is_in_recovery()') for n in NODES}
    if sorted(d.values()) != ['f','t']: return None
    if sum(api(n,'primary').returncode == 0 for n in NODES) != 1: return None
    return d

def snapshot(label):
    log('\n$ '+label)
    log(cmd(['ps']).stdout)
    for n in NODES:
        p=api(n,'patroni'); (RUN/f'{label}-{n}.json').write_text(p.stdout)
        if p.returncode==0:
            d=json.loads(p.stdout); log(f'{n}: role={d.get("role")} state={d.get("state")} timeline={d.get("timeline")}')
    log(cmd(['exec','-T','pg1','patronictl','-c','/etc/patroni/postgres1.yml','list']).stdout)

def main(scenario):
    log('Started '+datetime.datetime.now().astimezone().isoformat())
    log('Commands: docker compose; SQL via container psql; source scripts/verify.py')
    r=wait('exactly one primary and one read-only replica; REST agrees',roles)
    primary=next(n for n,v in r.items() if v=='f'); replica=next(n for n,v in r.items() if v=='t')
    log(f'Observed primary={primary}, replica={replica}')
    wait('HAProxy routes to writable primary',lambda:value(replica,'select pg_is_in_recovery()', 'haproxy')=='f')
    snapshot('initial')
    if not scenario: return
    token=uuid.uuid4().hex
    before='before_'+token; absent='absent_'+token; after='after_'+token
    table='public.ha_lab'
    log('$ psql primary: CREATE TABLE ha_lab; INSERT before marker')
    log(sql(primary,f'CREATE TABLE IF NOT EXISTS {table} (marker text PRIMARY KEY, phase text NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp()); INSERT INTO {table}(marker,phase) VALUES (\'{before}\',\'before failure\');').stdout)
    wait('direct replica has primary row',lambda:value(replica,f"SELECT count(*) FROM {table} WHERE marker='{before}'")=='1')
    log('$ psql replica: INSERT (must fail)')
    ro=sql(replica,f"INSERT INTO {table}(marker,phase) VALUES ('forbidden_{token}','readonly')",ok=False)
    log(ro.stdout)
    assert ro.returncode and 'read-only' in ro.stdout, 'Expected PostgreSQL read-only rejection'
    log('PASS direct write rejected by replica')
    log('$ psql via HAProxy: SELECT marker,phase')
    log(value(replica,f"SELECT marker,phase FROM {table} WHERE marker='{before}'",'haproxy'))
    log(f'$ docker compose stop -t 0 {primary} (abrupt stop; restart policy suppressed)')
    t0=time.monotonic(); log(cmd(['stop','-t','0',primary]).stdout)
    wait('survivor promoted',lambda:value(replica,'select pg_is_in_recovery()')=='f')
    promoted=time.monotonic()-t0
    wait('new SQL connection through HAProxy writes while former primary is absent',
         lambda: value(replica,f"INSERT INTO {table}(marker,phase) VALUES ('{absent}','during absence') ON CONFLICT DO NOTHING; SELECT count(*) FROM {table} WHERE marker='{absent}'",'haproxy').endswith('1'))
    failover=time.monotonic()-t0
    assert cmd(['ps','--status','running','--services']).stdout.split().count(primary)==0
    log(f'MEASURED promotion={promoted:.3f}s; successful proxy write={failover:.3f}s from stop request (1s polling, exec overhead included)')
    log(value(replica,f"SELECT marker,phase FROM {table} WHERE marker IN ('{before}','{absent}') ORDER BY marker",'haproxy'))
    log(f'$ docker compose start {primary}')
    log(cmd(['start',primary]).stdout)
    # Check every sampled writable SQL result, including during rejoin. No manual reinit.
    samples=[]
    def rejoined():
        states={}
        for n in NODES:
            p=sql(n,'select pg_is_in_recovery()',ok=False)
            states[n]=p.stdout.strip() if p.returncode==0 else 'unavailable'
        samples.append(states)
        if list(states.values()).count('f')>1: raise AssertionError('Two writable primaries!')
        return states.get(primary)=='t' and states.get(replica)=='f' and value(primary,f"SELECT count(*) FROM {table} WHERE marker='{absent}'")=='1'
    wait('former primary automatically rejoins as replica with missed row',rejoined,180)
    log('$ direct SELECT on returned former primary')
    log(value(primary,f"SELECT pg_is_in_recovery(); SELECT marker,phase FROM {table} WHERE marker IN ('{before}','{absent}') ORDER BY marker"))
    log(sql(replica,f"INSERT INTO {table}(marker,phase) VALUES ('{after}','after rejoin')",'haproxy').stdout)
    wait('subsequent streaming replication',lambda:value(primary,f"SELECT count(*) FROM {table} WHERE marker='{after}'")=='1')
    assert roles()
    snapshot('rejoined')
    log('$ primary: pg_stat_replication')
    log(value(replica,'SELECT application_name,state,sync_state,sent_lsn,write_lsn,flush_lsn,replay_lsn FROM pg_stat_replication'))
    log('$ primary: prerequisites')
    log(value(replica,'SHOW data_checksums; SHOW wal_log_hints; SHOW full_page_writes; SHOW synchronous_standby_names; SELECT timeline_id FROM pg_control_checkpoint()'))
    cmd(['logs','--no-color'],True)
    (RUN/'cluster-before-restart.log').write_text(cmd(['logs','--no-color']).stdout)
    systemid=value(replica,'SELECT system_identifier FROM pg_control_system()')
    log('$ docker compose down (NO -v), then up -d --wait --wait-timeout 180')
    log(cmd(['down']).stdout)
    log(cmd(['up','-d','--wait','--wait-timeout','180']).stdout)
    r=wait('one primary after container recreation',roles)
    p=next(n for n,v in r.items() if v=='f'); s=next(n for n,v in r.items() if v=='t')
    assert value(p,'SELECT system_identifier FROM pg_control_system()')==systemid
    wait('all 3 markers persisted on both nodes',lambda:all(value(n,f"SELECT count(*) FROM {table} WHERE marker IN ('{before}','{absent}','{after}')")=='3' for n in NODES))
    wait('HAProxy works after recreation',lambda:value(s,'select pg_is_in_recovery()','haproxy')=='f')
    snapshot('final')
    (RUN/'result.json').write_text(json.dumps(dict(status='PASS',initial_primary=primary,initial_replica=replica,promotion_seconds=promoted,proxy_write_seconds=failover,markers=[before,absent,after],system_identifier=systemid,rejoin_samples=samples,final_roles=r),indent=2))
    log('PASS ALL SCENARIOS; volumes retained; stand left running')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('--scenario',action='store_true')
    args=parser.parse_args()
    try:
        main(args.scenario)
    finally:
        (RUN/'cluster.log').write_text(cmd(['logs','--no-color'],False).stdout)
        log('Evidence: '+str(RUN)); LOG.close()
