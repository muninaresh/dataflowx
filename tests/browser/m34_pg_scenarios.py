import json, psycopg, sys
sys.path.insert(0,'.')
from engine.runner import run_spec
CONN={"type":"postgres","host":"127.0.0.1","port":5432,"database":"dfxtest","user":"dfx","password":"dfx","sslmode":"disable"}
res=lambda n: CONN
def setup():
    with psycopg.connect(host="127.0.0.1",dbname="dfxtest",user="dfx",password="dfx") as c:
        c.execute("DROP TABLE IF EXISTS public.m34_tc_target"); c.execute("CREATE TABLE public.m34_tc_target(id integer primary key, department text, status text, amount numeric, validation_status text)")
def rows():
    with psycopg.connect(host="127.0.0.1",dbname="dfxtest",user="dfx",password="dfx") as c:
        return [r[0] for r in c.execute("select id from public.m34_tc_target order by id")]
def spec(expr, **tgt):
    return {"spec_version":"1.0","nodes":[
      {"id":"src","type":"csv_source","config":{"path":"source_files/m34_tc_transactions.csv","schema":{"ID":"integer","AMOUNT":"decimal"}}},
      {"id":"tc","type":"transaction_control","config":{"expression":expr}},
      {"id":"tgt","type":"pg_target","config":{"connection":"pg","object":"public.m34_tc_target","strategy":"append","fields":[{"target":t.lower(),"source":t} for t in ("ID","DEPARTMENT","STATUS","AMOUNT","VALIDATION_STATUS")],**tgt}}],
      "edges":[{"from":"src.out","to":"tc.in"},{"from":"tc.out","to":"tgt.in"}]}
for bs in (1000,3,1):
  for name,expr,want in [
   ("commit_before+abort8","IIF(ID=8,ABORT('stop'),IIF(ID=5,TC_COMMIT_BEFORE,TC_CONTINUE_TRANSACTION))",[1,2,3,4]),
   ("commit_after+abort8","IIF(ID=8,ABORT('stop'),IIF(ID=5,TC_COMMIT_AFTER,TC_CONTINUE_TRANSACTION))",[1,2,3,4,5]),
   ("rollback_before","IIF(ID=5,TC_ROLLBACK_BEFORE,TC_CONTINUE_TRANSACTION)",[5,6,7,8]),
   ("rollback_after","IIF(ID=5,TC_ROLLBACK_AFTER,TC_CONTINUE_TRANSACTION)",[6,7,8]),
   ("continue+abort","IIF(ID=8,ABORT('stop'),TC_CONTINUE_TRANSACTION)",[]),
   ("conditional","IIF(VALIDATION_STATUS='ERROR',TC_ROLLBACK_AFTER,IIF(ID=4,TC_COMMIT_AFTER,TC_CONTINUE_TRANSACTION))",[1,2,3,4,6,7,8])]:
    setup(); r=run_spec(spec(expr),data_root="samples",batch_size=bs,connections=res); got=rows()
    print(bs,name,"OK" if got==want and r.get("targets") else "MISMATCH",got,r["status"],r.get("targets"),(r.get("error") or r.get("validation_errors") or "")[:60] if isinstance(r.get("error") or "",str) else r.get("validation_errors"))
