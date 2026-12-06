"""
test_two_stage.py - automatic checks for the TWO-STAGE application system
(main team -> 50% backup list -> replacement / promotion).

Run:  python test_two_stage.py
It uses a temporary database, so your real ngo.db is never touched.
"""
import sys, os, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import database
database.DATABASE_PATH = os.path.join(tempfile.mkdtemp(), "test_two_stage.db")   # temporary database
os.environ["NGO_REQUIRE_VERIFICATION"] = "0"
import app as A, database as D
from werkzeug.security import generate_password_hash
from datetime import date, timedelta
ok=0; bad=0
def check(name, cond):
    global ok,bad
    if cond: ok+=1; print("PASS", name)
    else: bad+=1; print("FAIL", name)

con=D.get_db_connection()
ngo=con.execute("SELECT ngo_id FROM NGOs WHERE verification_status='Verified' LIMIT 1").fetchone()[0]
future=(date.today()+timedelta(days=10)).isoformat()
con.execute("INSERT INTO Events(ngo_id,title,description,category,location,event_date,duration_hours,volunteers_required) VALUES(?,?,?,?,?,?,?,?)",
            (ngo,"Stage Test","d","Community","Town",future,4,4))
ev=con.execute("SELECT last_insert_rowid()").fetchone()[0]
vols=[]
for i in range(9):
    code=D.generate_volunteer_code(con)
    con.execute("INSERT INTO Volunteers(full_name,email,password_hash,phone,volunteer_code,email_verified) VALUES(?,?,?,?,?,1)",
                (f"Vol{i}",f"v{i}@t.com",generate_password_hash("x"),"9999999999",code))
    vols.append(con.execute("SELECT last_insert_rowid()").fetchone()[0])
con.commit(); con.close()

def client(role,uid):
    c=A.app.test_client()
    with c.session_transaction() as s: s["role"]=role; s["user_id"]=uid; s["user_name"]="Test User"
    return c
def vc(i): return client("volunteer",vols[i])
ngoc=client("ngo",ngo)
def q(sql,*a):
    c=D.get_db_connection(); r=c.execute(sql,a).fetchall(); c.close(); return r
def st(i): 
    r=q("SELECT status,is_backup FROM Applications WHERE volunteer_id=? AND event_id=?",vols[i],ev); return (r[0]["status"],r[0]["is_backup"]) if r else None
def appid(i): return q("SELECT application_id FROM Applications WHERE volunteer_id=? AND event_id=?",vols[i],ev)[0][0]
def review(i,d): return ngoc.post(f"/ngo/applications/{appid(i)}/review",data={"decision":d,"from":"event","event_id":ev},follow_redirects=True).get_data(as_text=True)
def stage(): 
    c=D.get_db_connection(); r=A.get_stage(c,ev); c.close(); return r

# --- backup stage NOT open before main complete
check("backup closed at start", stage()["backup_open"] is False and stage()["backup_capacity"]==2)
for i in range(4): vc(i).post(f"/volunteer/events/{ev}/apply",data={})
check("first 4 apply as MAIN (Pending, not backup)", all(st(i)==("Pending",0) for i in range(4)))
vc(8).post(f"/volunteer/events/{ev}/apply",data={})
check("5th applicant before completion is still MAIN pending (no backup yet)", st(8)==("Pending",0))
q_=None
for i in range(3): review(i,"approve")
check("3 approved -> backup still closed", stage()["backup_open"] is False)
txt=review(3,"approve")
check("4th approval completes main + opens backup", stage()["main_complete"] and stage()["backup_open"] and "BACKUP stage is now open" in txt)
check("main approval timestamp saved", q("SELECT reviewed_on FROM Applications WHERE application_id=?",appid(0))[0][0] is not None)
# extra pending main can't be approved
txt=review(8,"approve")
check("cannot approve 5th main (full)", st(8)[0]=="Pending" and "filled" in txt)
# apply as backup
r=vc(4).post(f"/volunteer/events/{ev}/apply",data={},follow_redirects=True)
check("apply after full -> Backup Pending, is_backup=1", st(4)==("Backup Pending",1))
vc(5).post(f"/volunteer/events/{ev}/apply",data={})
check("second backup applies", st(5)==("Backup Pending",1))
r=vc(6).post(f"/volunteer/events/{ev}/apply",data={},follow_redirects=True).get_data(as_text=True)
check("backup capacity (2 of 4*50%) never exceeded", st(6) is None and "backup list is full" in r)
check("backup not counted as main", stage()["main_approved"]==4 and stage()["backup_pending"]==2)
# duplicate
vc(4).post(f"/volunteer/events/{ev}/apply",data={})
check("no duplicate application", len(q("SELECT 1 FROM Applications WHERE volunteer_id=? AND event_id=?",vols[4],ev))==1)
# not auto approved; promote pending refused
before=stage()
r=ngoc.post(f"/ngo/events/{ev}/promote",data={"backup_application_id":appid(4)},follow_redirects=True).get_data(as_text=True)
check("cannot promote while no vacancy/unapproved", st(4)[0]=="Backup Pending")
# approve backup 4, reject backup 5
review(4,"approve"); review(5,"reject")
check("backup approve/reject separate statuses", st(4)[0]=="Backup Approved" and st(5)[0]=="Backup Rejected")
check("rejection frees a backup place (capacity counts active)", stage()["backup_seats_left"]==1)
r=ngoc.post(f"/ngo/events/{ev}/promote",data={"backup_application_id":appid(4)},follow_redirects=True).get_data(as_text=True)
check("no vacancy -> promotion refused", st(4)[0]=="Backup Approved" and "no free main position" in r)
# main volunteer 0 withdraws
vc(0).post(f"/volunteer/applications/{appid(0)}/withdraw",data={"reason":"ill"})
check("main volunteer withdrew", st(0)[0]=="Withdrawn" and stage()["vacancies"]==1)
# unapproved backup cannot be promoted: make vols[6] pending backup? use vols[5] rejected
r=ngoc.post(f"/ngo/events/{ev}/promote",data={"backup_application_id":appid(5),"replaces_application_id":appid(0)},follow_redirects=True).get_data(as_text=True)
check("rejected backup cannot be promoted", st(5)[0]=="Backup Rejected" and "cannot be promoted" in r)
# must choose replaced person
r=ngoc.post(f"/ngo/events/{ev}/promote",data={"backup_application_id":appid(4)},follow_redirects=True).get_data(as_text=True)
check("must choose who is replaced", st(4)[0]=="Backup Approved")
# detail page renders w/ replacement UI
page=ngoc.get(f"/ngo/events/{ev}").get_data(as_text=True)
check("event page shows replace form + both lists", "Replace a Main Volunteer" in page and "Backup Applicants" in page and "Main Volunteers" in page and "Vol4" in page)
r=ngoc.post(f"/ngo/events/{ev}/promote",data={"backup_application_id":appid(4),"replaces_application_id":appid(0)},follow_redirects=True).get_data(as_text=True)
check("approved backup promoted", st(4)[0]=="Promoted" and "promoted to the main team" in r)
check("original stays Withdrawn, promoted row links to it", st(0)[0]=="Withdrawn" and q("SELECT replaces_application_id,promoted_on FROM Applications WHERE application_id=?",appid(4))[0][0]==appid(0))
check("main count back to 4, requirement unchanged", stage()["main_approved"]==4 and q("SELECT volunteers_required FROM Events WHERE event_id=?",ev)[0][0]==4)
# promoted can't be promoted twice / replaced twice
r=ngoc.post(f"/ngo/events/{ev}/promote",data={"backup_application_id":appid(4),"replaces_application_id":appid(0)},follow_redirects=True)
check("promoted again refused", st(4)[0]=="Promoted" and stage()["main_approved"]==4)
# attendance for promoted works, withdrawn has none
today=date.today().isoformat()
c=D.get_db_connection(); c.execute("UPDATE Events SET event_date=? WHERE event_id=?",(today,ev)); c.commit(); c.close()
code4=q("SELECT volunteer_code FROM Volunteers WHERE volunteer_id=?",vols[4])[0][0]
code0=q("SELECT volunteer_code FROM Volunteers WHERE volunteer_id=?",vols[0])[0][0]
ngoc.post(f"/ngo/attendance/{ev}",data={"mode":"entry","volunteer_code":code4,"action":"check_in"},follow_redirects=True)
r0=ngoc.post(f"/ngo/attendance/{ev}",data={"mode":"entry","volunteer_code":code0,"action":"check_in"},follow_redirects=True).get_data(as_text=True)
att=q("SELECT a.volunteer_id FROM Attendance JOIN Applications a USING(application_id) WHERE a.event_id=?",ev)
print("attendance rows:",[x[0] for x in att], "(expect only promoted volunteer)")
check("attendance only for promoted, not withdrawn", [x[0] for x in att]==[vols[4]])

# --- NEW: a main volunteer REJECTED after approval can also be replaced, and a pending backup can be chosen ---
# vols[8] (Pending main) -> approve? main is full again, so first reject approved vols[1]
review(1,"reject")
check("rejecting an approved main volunteer frees a place", st(1)[0]=="Rejected" and stage()["vacancies"]==1)
page=ngoc.get(f"/ngo/events/{ev}").get_data(as_text=True)
check("rejected volunteer listed as 'being replaced'", "Rejected after approval" in page and "Replace a Main Volunteer" in page)
# vols[6] never applied (backup was full); free a place: reject vols[5]? it is already Backup Rejected.
# apply vols[6] as backup now that a rejected backup freed a seat
vc(6).post(f"/volunteer/events/{ev}/apply",data={})
check("backup place freed by rejection can be used", st(6)==("Backup Pending",1))
r=ngoc.post(f"/ngo/events/{ev}/promote",data={"backup_application_id":appid(6)},follow_redirects=True).get_data(as_text=True)
check("must say who is replaced", st(6)[0]=="Backup Pending")
r=ngoc.post(f"/ngo/events/{ev}/promote",data={"backup_application_id":appid(6),"replaces_application_id":appid(1)},follow_redirects=True).get_data(as_text=True)
check("pending backup approved + promoted in one step", st(6)[0]=="Promoted" and "approved and promoted" in r)
check("replacement recorded for the rejected volunteer", q("SELECT replaces_application_id FROM Applications WHERE application_id=?",appid(6))[0][0]==appid(1))
check("main team full again, requirement unchanged", stage()["main_approved"]==4 and stage()["vacancies"]==0)


# --- NEW: outdated applications are removed automatically (Pending / Backup Pending of a past event) ---
con=D.get_db_connection()
past=(date.today()-timedelta(days=3)).isoformat()
con.execute("INSERT INTO Events(ngo_id,title,description,category,location,event_date,duration_hours,volunteers_required) VALUES(?,?,?,?,?,?,?,?)",
            (ngo,"Old Event","d","Community","Town",past,2,5))
old_ev=con.execute("SELECT last_insert_rowid()").fetchone()[0]
for vid,stt,flag in ((vols[0],"Pending",0),(vols[1],"Backup Pending",1),(vols[2],"Approved",0),(vols[3],"Rejected",0)):
    con.execute("INSERT INTO Applications(volunteer_id,event_id,status,is_backup) VALUES(?,?,?,?)",(vid,old_ev,stt,flag))
con.commit(); con.close()
removed=A.remove_outdated_applications()
left=[r[0] for r in q("SELECT status FROM Applications WHERE event_id=? ORDER BY status",old_ev)]
check("outdated Pending and Backup Pending applications are deleted", removed>=2 and "Pending" not in left and "Backup Pending" not in left)
check("Approved and Rejected history of a past event is kept", sorted(left)==["Approved","Rejected"])
check("pending applications of upcoming events are kept", len(q("SELECT 1 FROM Applications WHERE event_id=? AND status IN ('Pending','Backup Pending')",ev))>=1)

# volunteer pages render
for i in (0,3,4,5,8):
    for url in ("/volunteer/dashboard","/volunteer/applications","/volunteer/applications?status=Backup","/volunteer/approved",f"/volunteer/events/{ev}","/volunteer/events"):
        code=vc(i).get(url).status_code
        if code!=200: check(f"{url} as vol{i}",False)
for url in ("/ngo/dashboard","/ngo/events","/ngo/applications","/ngo/applications?status=Backup","/ngo/applications?status=Approved",f"/ngo/events/{ev}"):
    check(url+" 200", ngoc.get(url).status_code==200)
check("approved tab includes promoted", "Vol4" in ngoc.get("/ngo/applications?status=Approved").get_data(as_text=True))
check("volunteer approved page includes promoted", "Stage Test" in vc(4).get("/volunteer/approved").get_data(as_text=True))
print(f"\n{ok} passed, {bad} failed")
sys.exit(1 if bad else 0)
