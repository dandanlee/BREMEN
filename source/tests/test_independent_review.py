import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from office import backup, independent_review as review, support
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from office.engine import execution_metrics
from test_office import reports, wait_for, write
from test_support import contract, tool, answer as proposal


def verdict(*levels, coverage="checked", path="core.py"):
    return dict(coverage=coverage,summary="저장 사본만 확인",findings=[
        dict(severity=level,recordLoss="notEstablished",path=path,evidence="값이 1인 경우 결과가 다릅니다.",action="요구값 2를 확인하세요.")
        for level in levels])


def start(ext):
    return tool(ext,"review_milestone",milestone="첫 모듈",paths=["core.py"])


class Provider:
    def __init__(self, primary, reviewer):
        self.observers=threading.local()
        self.primary,self.reviewer=primary,reviewer
        self.calls=[]

    def specialist(self,profile,model,effort,instructions,data,schema,stop,progress,work,external=None):
        self.calls.append((profile["id"],model,effort,data,work,external))
        self.observers.started(dict(prompt=json.dumps(data),model=model,effort=effort,instructions=instructions))
        if schema is review.ANSWER:
            return self.reviewer(data,stop),dict(input=7,output=3)
        if schema is support.ANSWER:
            return proposal(),dict(input=5,output=1)
        result=self.primary(work,external,stop,data)
        return dict(reports(),files=result or [],artifacts=[]),dict(input=10,output=2)


class IndependentReviewTests(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root=Path(root.name)
        self.enter=threading.Event()
        self.release=threading.Event()

    def submit(self,primary,reviewer=lambda d,s:verdict(),limit=4,**changes):
        self.provider=Provider(primary,reviewer)
        self.office=Office(self.root/"source",self.provider)
        self.addCleanup(self.office.close)
        self.addCleanup(self.release.set)
        self.office.capacity=lambda:(limit,"fixed")
        self.params=dict(mode="development",command="값을 2로 만들어 줘",messageId="milestone-first-01",
                         searchMode="off",account="codex",mcpServers=[],milestoneReview="on")
        self.params.update(changes)
        row=Bridge(self.office).request("primarySend",self.params)
        self.job=self.office.jobs[row["job"]]
        return self.job

    def ended(self,state="done"):
        wait_for(lambda:self.job["status"] in ("done","blocked","failed","awaiting","paused"))
        self.assertEqual(self.job["status"],state,self.job.get("error"))
        wait_for(lambda:not self.office.live)

    def test_deferred_review_keeps_selected_files_and_conditions_only(self):
        def author(work,ext,*a):
            work.save_edits([write("core.py","n=2"),write("local.py","hidden=1")])
            self.assertTrue(ext.call("review_milestone",dict(milestone="핵심",paths=["core.py"]))["isError"])
        j=self.submit(author,limit=1,delivery=dict(sample=True,criteria=["값은 2"],requiredFiles=["core.py"]))
        self.ended()
        sent=self.provider.calls[-1][3]
        self.assertEqual(sent["files"],{"core.py":"n=2"})
        self.assertEqual(sent["deliveryRequirements"],dict(criteria=["값은 2"],requiredFiles=["core.py"]))
        self.assertEqual(j["reviewOutside"],["local.py"])

    def test_final_addition_blocks_then_repairs_all_without_passing_verdict(self):
        def author(work,ext,stop,data):
            if "previousMilestoneReview" in data:
                return [write("extra.py","n=2")]
            work.save_edits([write("core.py","n=2")])
            start(ext)
            return [write("extra.py","n=1")]
        def reader(data,stop):
            if "extra.py" in data["files"]:
                self.assertNotIn("findings",data["recheck"])
                self.assertTrue(data["recheck"]["changed"])
                if data["files"]["extra.py"]=="n=1":
                    return verdict("Major",path="extra.py")
            return verdict()
        j=self.submit(author,reader,milestoneReview="final")
        self.ended()
        r=j["milestoneReviews"]
        self.assertEqual([len(x["paths"]) for x in r],[1,2,2])
        self.assertEqual([x.get("decision") for x in r],[None,"hold","allow"])
        self.assertEqual(j["files"]["extra.py"],"n=2")
        self.assertTrue(review.cleared(j,j["files"]))
        self.assertFalse(review.cleared(j,dict(j["files"],late="extra")))
        self.assertFalse(review.cleared(j,{"core.py":"n=2"}))
        self.assertEqual(j["reviewOutside"],[])

    def test_final_reuses_identical_copy(self):
        def author(work,ext,*a):
            work.save_edits([write("core.py","n=2")])
            start(ext)
        j=self.submit(author,milestoneReview="final")
        self.ended()
        self.assertEqual(j["modelCalls"],2)
        self.assertEqual(execution_metrics(j)["milestoneReview"]["mode"],"final")

    def test_expansion_cannot_dismiss_unchanged_blocker(self):
        def author(work,ext,stop,data):
            if "previousMilestoneReview" not in data:
                work.save_edits([write("core.py","n=1")])
                start(ext)
                return [write("later.py","n=3")]
        j=self.submit(author,lambda *a:verdict("Major"),milestoneReview="final")
        self.ended("blocked")
        self.assertEqual(len(j["milestoneReviews"]),1)
        self.assertFalse(j["files"])

    def test_final_does_not_pass_oversize_or_truncate(self):
        def author(work,ext,*a):
            work.save_edits([write("core.py","n=2")])
            start(ext)
            return [write("large.txt","a"*700)]
        with patch.object(review,"MAX_CHARS",500):
            j=self.submit(author,milestoneReview="final")
            self.ended("blocked")
        self.assertFalse(review.cleared(j,{"core.py":"n=2","large.txt":"a"*700}))
        self.assertEqual(j["reviewOutside"],["large.txt"])

    def test_critical_records_submission_wait_even_when_author_is_stopped(self):
        import time
        def reader(data,stop):
            if data["files"]["core.py"]=="n=1":
                time.sleep(.06)
                return verdict("Critical")
            return verdict()
        def author(work,ext,stop,data):
            return [write("core.py","n=2" if "previousMilestoneReview" in data else "n=1")]
        j=self.submit(author,reader,milestoneReview="final")
        self.ended()
        row=j["milestoneReviews"][0]
        self.assertGreater(row["waitSeconds"],0)
        self.assertNotIn("waitingSince",row)

    def test_demonstrated_record_loss_stops_even_if_reviewer_says_major(self):
        interrupted=threading.Event()
        def author(work,ext,stop,data):
            if "previousMilestoneReview" in data:
                return [write("core.py","n=2")]
            work.save_edits([write("core.py","n=1")])
            start(ext)
            if stop.wait(4):interrupted.set()
        def reader(data,stop):
            if data["files"]["core.py"]=="n=2":return verdict()
            answer=verdict("Major")
            answer["findings"][0].update(recordLoss="demonstrated",evidence="한 팀 변경 시 다른 팀 자료도 지워집니다.")
            return answer
        j=self.submit(author,reader,milestoneReview="final")
        self.ended()
        self.assertTrue(interrupted.is_set())
        first=j["milestoneReviews"][0]
        self.assertEqual(first["decision"],"stop")
        self.assertEqual(first["findings"][0]["severity"],"Critical")
        self.assertEqual(first["findings"][0]["reportedSeverity"],"Major")
        self.assertEqual(j["files"]["core.py"],"n=2")

    def test_loss_words_alone_do_not_change_severity(self):
        def reader(data,stop):
            result=verdict("Suggestion")
            result["findings"][0]["evidence"]="임시 사본의 clear()는 원본 삭제나 데이터 손실을 일으키지 않습니다."
            return result
        j=self.submit(lambda *a:[write("core.py","n=2")],reader,milestoneReview="final")
        self.ended()
        row=j["milestoneReviews"][0]
        self.assertEqual(row["decision"],"allow")
        self.assertEqual(row["findings"][0]["severity"],"Suggestion")
        self.assertEqual(j["modelCalls"],2)

    def test_final_requires_saved_sources(self):
        j=self.submit(lambda *a:None,milestoneReview="final")
        self.ended("blocked")
        self.assertFalse(review.cleared(j,{}))

    def test_off_is_one_call_and_duplicate_cannot_change_setting(self):
        j=self.submit(lambda *a:[write("core.py","n=2")],milestoneReview="off")
        self.ended()
        self.assertEqual(j["modelCalls"],1)
        self.assertNotIn("milestoneReview",execution_metrics(j))
        self.assertFalse(self.provider.calls[0][-1])
        with self.assertRaises(ValueError):
            Bridge(self.office).request("primarySend",dict(self.params,milestoneReview="on"))

    def test_unsupported_is_refused_before_dispatch(self):
        with self.assertRaises(ValueError):
            self.submit(lambda *a:None,account="ollama")
        self.assertFalse(self.office.jobs)

    def test_empty_answer_is_not_marked_reviewed(self):
        j=self.submit(lambda *a:None)
        self.ended()
        self.assertEqual(j["reviewState"],"noFiles")
        self.assertEqual(j["modelCalls"],1)

    def test_parallel_read_only_snapshot_minor_suggestion_nonblocking(self):
        def author(work,ext,stop,data):
            work.save_edits([write("core.py","n=2"),write("private.py","x=42")])
            self.assertTrue(ext.call("review_milestone",dict(milestone="a",paths=["../other"]))["isError"])
            first=start(ext)
            self.assertTrue(self.enter.wait(3))
            self.assertEqual(start(ext)["id"],first["id"])
            self.assertEqual(tool(ext,"read_milestone_review")["status"],"running")
            self.assertEqual(len(self.office.snapshot()["active"]),2)
            work.save_edits([write("next.py","n=3")])
            self.release.set()
        def reader(data,stop):
            self.enter.set()
            self.release.wait(4)
            self.assertEqual(set(data),{"request","milestone","files"})
            self.assertEqual(data["files"],{"core.py":"n=2"})
            data["files"]["core.py"]="forged"
            return verdict("Minor","Suggestion")
        j=self.submit(author,reader)
        self.ended()
        main,independent=self.provider.calls
        self.assertEqual(main[:3],independent[:3])
        self.assertEqual(independent[-2:],(None,None))
        r=j["milestoneReviews"][0]
        self.assertEqual(r["files"],{"core.py":"n=2"})
        self.assertEqual(r["decision"],"allow")
        self.assertEqual(j["files"]["next.py"],"n=3")
        self.assertEqual(j["usage"],dict(input=17,output=5))
        self.assertEqual(j["accountUsage"][main[0]],j["usage"])
        m=execution_metrics(j)
        self.assertEqual(m["peak"],2)
        self.assertEqual([p["purpose"] for p in m["calls"]],["task","milestoneReview"])
        self.assertNotIn("milestoneReviews",self.office.detail(j["id"]))
        self.assertNotIn("files",m["milestoneReview"]["rows"][0])
        self.assertEqual(self.office.conversation(j["thread"])["turns"][0]["milestoneReview"]["state"],"cleared")

    def test_capacity_one_defers_to_submission_and_reuses_primary_slot(self):
        def author(work,ext,*a):
            work.save_edits([write("core.py","n=2")])
            self.assertTrue(ext.call("review_milestone",dict(milestone="첫 모듈",paths=["core.py"]))["isError"])
        def reader(*a):
            self.assertEqual(len(self.office.live),1)
            return verdict()
        j=self.submit(author,reader,limit=1)
        self.ended()
        self.assertFalse(j["milestoneReviews"][0]["parallel"])
        self.assertEqual(execution_metrics(j)["peak"],1)

    def test_changed_snapshot_rechecked_old_critical_does_not_stop_new_version(self):
        def author(work,ext,*a):
            work.save_edits([write("core.py","n=1")])
            start(ext)
            work.save_edits([write("core.py","n=2")])
            self.release.set()
        def reader(data,stop):
            if data["files"]["core.py"]=="n=1":
                self.release.wait(4)
                return verdict("Critical")
            return verdict()
        j=self.submit(author,reader)
        self.ended()
        old,new=j["milestoneReviews"]
        self.assertNotEqual(old["digest"],new["digest"])
        self.assertTrue(old["superseded"] and old["stale"])
        self.assertEqual(j["modelCalls"],3)
        self.assertEqual(new["decision"],"allow")
        self.assertFalse(review.cleared(j,{"core.py":"n=3"}))

    def test_recheck_distinguishes_current_copy_from_original_without_sharing_verdict(self):
        title="수정 전 원본"
        def author(work,ext,*a):
            work.save_edits([write("core.py","n=1")])
            tool(ext,"review_milestone",milestone=title,paths=["core.py"])
            wait_for(lambda:tool(ext,"read_milestone_review")["status"]=="checked")
            return [write("core.py","n=2")]
        j=self.submit(author,lambda d,s:verdict("Major") if "recheck" not in d else verdict())
        self.ended()
        old,new=j["milestoneReviews"]
        payload=self.provider.calls[-1][3]
        self.assertEqual(payload,dict(request=j["command"],milestone="현재 사본 재검토",files={"core.py":"n=2"},
            recheck=dict(originalMilestone=title,previousDigest=old["digest"],previousStatus="checked",changed=True)))
        self.assertEqual(new["recheckOf"],old["digest"])
        self.assertEqual(old["findings"][0]["severity"],"Major")
        self.assertEqual(new["decision"],"allow")

    def test_critical_immediately_interrupts_only_this_author_then_repairs(self):
        interrupted=threading.Event()
        def author(work,ext,stop,data):
            if "previousMilestoneReview" in data:
                self.assertEqual(work.files["core.py"],"n=1")
                return [write("core.py","n=2")]
            work.save_edits([write("core.py","n=1")])
            start(ext)
            if stop.wait(4):
                interrupted.set()
            return [write("core.py","n=99")]
        def reader(data,stop):
            return verdict("Critical") if data["files"]["core.py"]=="n=1" else verdict()
        j=self.submit(author,reader)
        self.ended()
        self.assertTrue(interrupted.is_set())
        self.assertEqual(j["milestoneReviews"][0]["decision"],"stop")
        self.assertEqual(j["files"]["core.py"],"n=2")
        self.assertEqual(j["modelCalls"],4)

    def test_major_allows_unrelated_edits_then_requires_primary_fix(self):
        def author(work,ext,stop,data):
            if "previousMilestoneReview" in data:
                self.assertEqual(work.files["later.py"],"ok=True")
                return [write("core.py","n=2")]
            work.save_edits([write("core.py","n=1")])
            start(ext)
            wait_for(lambda:tool(ext,"read_milestone_review")["status"]=="checked")
            self.assertFalse(stop.is_set())
            work.save_edits([write("later.py","ok=True")])
        j=self.submit(author,lambda d,s:verdict("Major") if d["files"]["core.py"]=="n=1" else verdict())
        self.ended()
        self.assertEqual(j["milestoneReviews"][0]["decision"],"hold")
        self.assertEqual(j["files"]["core.py"],"n=2")
        self.assertEqual(j["usage"],dict(input=34,output=10))

    def test_unchanged_blocker_never_publishes_or_loops(self):
        j=self.submit(lambda *a:[write("core.py","n=1")],lambda *a:verdict("Major"))
        self.ended("blocked")
        self.assertEqual(j["modelCalls"],3)
        self.assertNotIn("core.py",j["files"])
        self.assertEqual(j["reviewState"],"blocked")

    def test_second_blocker_holds_and_explicit_resume_rechecks(self):
        values=iter([1,3,2])
        j=self.submit(lambda *a:[write("core.py","n="+str(next(values)))],
                      lambda d,s:verdict() if d["files"]["core.py"]=="n=2" else verdict("Major"))
        self.ended("blocked")
        self.assertEqual(len(j["milestoneReviews"]),2)
        self.office.control(j["id"],"resume")
        self.ended()
        self.assertEqual(j["files"]["core.py"],"n=2")
        self.assertEqual(len(j["milestoneReviews"]),3)

    def test_unknown_file_or_mutating_output_cannot_pass(self):
        j=self.submit(lambda *a:[write("core.py","n=2")],lambda *a:verdict("Minor",path="unseen.py"))
        self.ended("blocked")
        self.assertEqual(j["milestoneReviews"][0]["status"],"failed")
        with self.assertRaises(ValueError):
            review.validate(dict(verdict(),files=[write("core.py","n=0")]),j["milestoneReviews"][0])

    def test_inconclusive_is_not_clear_and_resume_retries(self):
        answers=iter([verdict(coverage="insufficient"),verdict()])
        j=self.submit(lambda *a:[write("core.py","n=2")],lambda *a:next(answers))
        self.ended("blocked")
        self.assertEqual(j["reviewState"],"unverified")
        self.office.control(j["id"],"resume")
        self.ended()
        self.assertEqual(j["reviewState"],"cleared")

    def test_timeout_keeps_draft_and_ignores_late_report(self):
        with patch.object(review,"TIMEOUT",.12):
            j=self.submit(lambda *a:[write("core.py","n=2")],lambda d,s:(s.wait(3),verdict())[1])
            self.ended("blocked")
        self.assertEqual(j["milestoneReviews"][0]["status"],"timeout")
        self.assertTrue(j["stages"][0]["pendingEdits"])
        self.assertFalse(j["files"])

    def test_pause_crash_and_resume_preserve_snapshot(self):
        def reader(data,stop):
            if not self.enter.is_set():
                self.enter.set()
                stop.wait(5)
            return verdict()
        j=self.submit(lambda *a:[write("core.py","n=2")],reader)
        self.assertTrue(self.enter.wait(4))
        dest=self.root/"restored"
        dest.mkdir()
        with self.office.lock:
            backup.write_copy(self.office.db,dest/"office.sqlite3")
        self.office.control(j["id"],"pause")
        self.ended("paused")
        self.assertEqual(j["milestoneReviews"][0]["status"],"cancelled")
        copy=Office(dest,self.provider,start=False)
        self.addCleanup(copy.close)
        old=copy.jobs[j["id"]]
        self.assertEqual(old["milestoneReviews"][0]["status"],"interrupted")
        self.assertTrue(execution_metrics(old)["partial"])
        self.office.control(j["id"],"resume")
        self.ended()
        self.assertEqual(j["modelCalls"],4)

    def test_support_and_independent_review_have_separate_roles(self):
        def author(work,ext,*a):
            sid=tool(ext,"start_support",**contract())["id"]
            self.assertEqual(tool(ext,"get_support",id=sid,action="wait")["status"],"ready")
            work.save_edits([write("core.py","n=2")])
            start(ext)
        j=self.submit(author,support="auto")
        self.ended()
        self.assertEqual([p["purpose"] for p in j["sentPrompts"]],["task","support","milestoneReview"])
        self.assertEqual(j["usage"],dict(input=22,output=6))
