#!/usr/bin/env python3
import verify as v
import datetime,json,time,uuid,subprocess,threading,html,urllib.parse
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from pathlib import Path
R=v.RUN; (R/'screenshots').mkdir(); results=[]; latest=''; count=0
class Page(BaseHTTPRequestHandler):
 def do_GET(self):
  if self.path.startswith('/favicon.ico'):
   self.send_response(204);self.end_headers();return
  phase=urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get('phase',['Live'])[0]
  blocks=[('docker compose ps',v.cmd(['ps']).stdout)]
  for n in v.NODES:
   blocks.append((n+' /patroni',v.api(n,'patroni').stdout))
   p=v.sql(n,'SELECT pg_is_in_recovery(); SELECT marker,phase FROM public.ha_lab ORDER BY created_at DESC LIMIT 5;',ok=False)
   blocks.append((n+' SQL: recovery; последние 5 строк',p.stdout))
  blocks.append(('Последняя фактически выполненная проверка',latest))
  body='<html><meta charset="utf-8"><style>body{font:18px sans-serif;background:#eef3f8;color:#18344c;margin:28px}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:white;padding:18px;font:15px monospace;border-left:5px solid #2872a0}h2{font-size:20px}</style><h1>PostgreSQL HA · '+html.escape(phase)+'</h1><p>'+datetime.datetime.now().astimezone().isoformat()+'</p>'
  for name,out in blocks: body+='<h2>'+html.escape(name)+'</h2><pre>'+html.escape(out)+'</pre>'
  self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(body.encode())
 def log_message(self,*a):pass
server=ThreadingHTTPServer(('127.0.0.1',18765),Page);threading.Thread(target=server.serve_forever,daemon=True).start()
def shot(label,stats=False):
 global count
 count+=1
 subprocess.run(['node',str(v.ROOT/'scripts/browser-shot.cjs'), 'http://127.0.0.1:17000/' if stats else 'http://127.0.0.1:18765/?phase='+urllib.parse.quote(label),str(R/'screenshots'/f'{count:02d}-{label}.png')],check=True,timeout=40)
def q(n,s,host='127.0.0.1',ok=True):
 global latest
 p=v.sql(n,s,host,ok);latest=f'{n} → {host}\nSQL> {s}\n{p.stdout}';v.log(latest);return p.stdout.strip()
def marker(n,m,phase,host='haproxy'):
 return q(n,f"INSERT INTO public.ha_lab(marker,phase) VALUES ('{m}','{phase}') ON CONFLICT DO NOTHING; SELECT count(*) FROM public.ha_lab WHERE marker='{m}';",host).endswith('1')
try:
 roles=v.wait('healthy initial roles',v.roles);p=next(n for n,r in roles.items() if r=='f');s=next(n for n in roles if n!=p)
 q(p,'CREATE TABLE IF NOT EXISTS public.ha_lab(marker text PRIMARY KEY, phase text NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp())')
 shot('initial');shot('haproxy-initial',True)
 out=v.sql(s,"INSERT INTO public.ha_lab(marker,phase) VALUES ('must_fail','readonly')",ok=False); latest=out.stdout;v.log(latest);assert out.returncode and 'read-only' in latest
 shot('readonly')
 for mode in ['graceful','abrupt','replica']:
  roles=v.wait('roles before '+mode,v.roles);p=next(n for n,r in roles.items() if r=='f');s=next(n for n in roles if n!=p)
  token=mode+'_'+uuid.uuid4().hex;before=token+'_before';missed=token+'_absent';after=token+'_after'
  marker(p,before,'before '+mode)
  lsn=q(p,'SELECT pg_current_wal_lsn()')
  v.wait('full WAL replay before '+mode,lambda:q(s,f"SELECT pg_last_wal_replay_lsn() >= '{lsn}'::pg_lsn")=='t')
  shot(mode+'-before')
  target=s if mode=='replica' else p;survivor=p if mode=='replica' else s
  baseline={n:v.cmd(['logs','--no-color',n]).stdout.splitlines() for n in v.NODES};args=['stop']+(['-t','0'] if mode=='abrupt' else [])+[target]
  v.log('$ docker compose '+' '.join(args));t=time.monotonic();v.log(v.cmd(args).stdout)
  v.wait('survivor writable',lambda:q(survivor,'SELECT pg_is_in_recovery()')=='f');promotion=time.monotonic()-t
  v.wait('proxy INSERT absent',lambda:marker(survivor,missed,'during '+mode));write=time.monotonic()-t
  assert target not in v.cmd(['ps','--status','running','--services']).stdout.split()
  q(survivor,f"SELECT marker,phase FROM public.ha_lab WHERE marker IN ('{before}','{missed}'); SELECT pg_is_in_recovery()",'haproxy')
  shot(mode+'-absent');shot(mode+'-haproxy-absent',True)
  v.log(v.cmd(['start',target]).stdout)
  v.wait('returned replica has missing marker',lambda:q(target,f"SELECT pg_is_in_recovery() AND EXISTS(SELECT 1 FROM public.ha_lab WHERE marker='{missed}')")=='t',180)
  marker(survivor,after,'after '+mode)
  v.wait('subsequent replication',lambda:q(target,f"SELECT count(*) FROM public.ha_lab WHERE marker='{after}'")=='1')
  assert v.roles();shot(mode+'-returned')
  delta=[]
  for n in v.NODES:
   current=v.cmd(['logs','--no-color',n]).stdout.splitlines();old=baseline[n];i=0
   while i<min(len(current),len(old)) and current[i]==old[i]:i+=1
   (R/(mode+'-'+n+'-raw.log')).write_text('\n'.join(current))
   if n==target:delta=current[i:]
  log='\n'.join(delta);(R/(mode+'-delta.log')).write_text(log)
  rewind='pg_rewind exit code=0' in log
  results.append(dict(mode=mode,primary_before=p,stopped=target,primary_after=survivor,promotion_seconds=promotion if mode!='replica' else None,write_seconds=write,rewind=rewind,markers=[before,missed,after],status='PASS'))
 (R/'results.json').write_text(json.dumps(results,indent=2));v.snapshot('final');v.log(q(survivor,'SELECT application_name,state,sync_state,replay_lsn FROM pg_stat_replication'))
 v.log('ALL THREE EXPERIMENTS PASS')
finally:
 for n in v.NODES:v.cmd(['start',n],False)
 (R/'cluster.log').write_text(v.cmd(['logs','--no-color']).stdout);server.shutdown();v.LOG.close()
print(R)
