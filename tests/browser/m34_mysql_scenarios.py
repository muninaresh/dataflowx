import sys, pymysql; sys.path.insert(0,'.')
from engine.runner import run_spec
CFG={"type":"mysql","host":"127.0.0.1","port":3306,"database":"dfxtest","user":"dfx","password":"dfx","sslmode":"disable"}
FIELDS=("ID","DEPARTMENT","STATUS","AMOUNT","VALIDATION_STATUS")
def db(): return pymysql.connect(host="127.0.0.1",user="dfx",password="dfx",database="dfxtest",autocommit=True)
def setup(pre=None):
    c=db().cursor(); c.execute("DROP TABLE IF EXISTS m34_tc_target"); c.execute("CREATE TABLE m34_tc_target (id int primary key, department varchar(50), status varchar(50), amount decimal(12,2), validation_status varchar(50)) ENGINE=InnoDB")
    if pre: c.execute("INSERT INTO m34_tc_target (id) VALUES (%s)",(pre,))
def ids(): c=db().cursor(); c.execute("select id from m34_tc_target order by id"); return [r[0] for r in c.fetchall()]
def spec(expr, **t):
    return {"spec_version":"1.0","nodes":[{"id":"src","type":"csv_source","config":{"path":"source_files/m34_tc_transactions.csv","schema":{"ID":"integer","AMOUNT":"decimal"}}},
     {"id":"tc","type":"transaction_control","config":{"expression":expr}},
     {"id":"tgt","type":"mysql_target","config":{"connection":"my","object":"dfxtest.m34_tc_target","strategy":"append","fields":[{"target":f.lower(),"source":f} for f in FIELDS],**t}}],
     "edges":[{"from":"src.out","to":"tc.in"},{"from":"tc.out","to":"tgt.in"}]}
bad=0
def chk(label, got, want, r):
    global bad; ok = got==want; bad += (not ok); print("OK  " if ok else "FAIL", label, got, r["status"], (r["targets"] or {}).get("tgt"))
for bs in (1000,3,1):
  for label,expr,want in [("commit_before+abort8","IIF(ID=8,ABORT('stop'),IIF(ID=5,TC_COMMIT_BEFORE,TC_CONTINUE_TRANSACTION))",[1,2,3,4]),
    ("commit_after+abort8","IIF(ID=8,ABORT('stop'),IIF(ID=5,TC_COMMIT_AFTER,TC_CONTINUE_TRANSACTION))",[1,2,3,4,5]),
    ("rollback_before","IIF(ID=5,TC_ROLLBACK_BEFORE,TC_CONTINUE_TRANSACTION)",[5,6,7,8]),
    ("rollback_after","IIF(ID=5,TC_ROLLBACK_AFTER,TC_CONTINUE_TRANSACTION)",[6,7,8]),
    ("continue+abort8","IIF(ID=8,ABORT('stop'),TC_CONTINUE_TRANSACTION)",[]),
    ("conditional","IIF(VALIDATION_STATUS='ERROR',TC_ROLLBACK_AFTER,IIF(ID=4,TC_COMMIT_AFTER,TC_CONTINUE_TRANSACTION))",[1,2,3,4,6,7,8])]:
    setup(); r=run_spec(spec(expr),data_root="samples",batch_size=bs,connections=lambda n:CFG); chk(f"bs={bs} {label}", ids(), want, r)
setup(7); r=run_spec(spec("IIF(ID=4,TC_COMMIT_AFTER,TC_CONTINUE_TRANSACTION)"),data_root="samples",connections=lambda n:CFG)
chk("db error (dup key at row 7): 1-4 committed, 5-6 rolled back", ids(), [1,2,3,4,7], r); print("   run status:", r["status"], "| outcome:", r["targets"]["tgt"]["status"])
# validation refuses commit_interval on MySQL too
r=run_spec(spec("TC_COMMIT_AFTER",operation={"commit_interval":10}),data_root="samples",connections=lambda n:CFG); print("commit_interval refused:", "cannot be combined" in str(r.get("validation_errors") or r.get("error")))
print("MYSQL MISMATCHES:", bad)

print("---- MySQL failure cases")
def run_fail(expr, **kw):
    sp=spec(expr); sp["settings"]={"error_policy":"fail"}; return run_spec(sp,data_root="samples",connections=lambda n:CFG,**kw)
setup(7); r=run_fail("IIF(ID=4,TC_COMMIT_AFTER,TC_CONTINUE_TRANSACTION)")
chk("error_policy=fail, dup key at row 7: 1-4 committed, 5-6 rolled back", ids(), [1,2,3,4,7], r); print("   ", r["status"], r["targets"]["tgt"]["status"], (r.get("error") or "")[:90])
from engine import mysql_ops
orig=mysql_ops.MySqlTarget.process
def killer(last):
    def process(self, rows):
        out=orig(self, rows)
        if rows and rows[-1]["ID"]==last:
            admin=pymysql.connect(host="127.0.0.1",user="dfx",password="dfx",autocommit=True); admin.cursor().execute(f"KILL {self.conn.thread_id()}"); admin.close()
        return out
    return process
for last, want, label in [(4,[],"connection killed before the commit (after record 4)"),(5,[1,2,3,4],"connection killed after the first commit")]:
    setup(); mysql_ops.MySqlTarget.process=killer(last)
    try: r=run_fail("IIF(ID=4,TC_COMMIT_AFTER,TC_CONTINUE_TRANSACTION)",batch_size=1)
    finally: mysql_ops.MySqlTarget.process=orig
    chk(label, ids(), want, r); print("   ", r["status"], r["targets"]["tgt"]["status"], (r.get("error") or "")[:110], "| password in error:", "dfx@" in str(r.get("error")))
print("MYSQL MISMATCHES (final):", bad)
