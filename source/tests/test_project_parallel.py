import tempfile
import threading
import unittest
from unittest.mock import patch

from office import execution
from historical_office import HistoricalOffice as Office
from test_office import ScriptedProvider, reports, wait_for


class ProjectParallelTests(unittest.TestCase):
    def office(self, provider=None):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        office = Office(directory.name, provider, start=provider is not None)
        self.addCleanup(office.close)
        return office

    def test_retry_belongs_to_original_destination(self):
        o = self.office()
        a, b = [o.save_project(None, name, "", [])["id"] for name in ("가", "나")]
        args = dict(command="같은 요청", mode="question", primary=True, message_id="repeat-0001")
        one = o.send_chat(project=a, **args)
        self.assertEqual(o.send_chat(project=a, **args), one)
        for other in (b, None):
            with self.assertRaises(ValueError):
                o.send_chat(project=other, **args)
        o.move_thread(one["thread"], b)
        for other in (a, b):
            with self.assertRaises(ValueError):
                o.send_chat(project=other, **args)
        self.assertEqual(len(o.jobs), 1)

    def test_retry_in_existing_thread_and_branch(self):
        o = self.office()
        project = o.save_project(None, "가", "", [])["id"]
        args = dict(command="같은 요청", mode="question", primary=True)
        first = o.send_chat(project=project, message_id="initial-0001", **args)
        o.jobs[first['job']]['status'] = 'done'
        follow = dict(thread=first["thread"], message_id="repeat-thread", **args)
        expected = o.send_chat(**follow)
        self.assertEqual(o.send_chat(project=project, **follow), expected)
        branch = dict(source_job=first["job"], message_id="repeat-branch", **args)
        result = o.send_chat(**branch)
        self.assertEqual(o.send_chat(project=project, **branch), result)
        with self.assertRaises(ValueError):
            o.send_chat(project=project, message_id="repeat-branch", **args)
        with self.assertRaises(ValueError):
            o.send_chat(project=project, message_id="repeat-thread", **args)

    def test_distinct_projects_only_count_once_and_only_while_working(self):
        def job(project, events, status="done"):
            return dict(projectContext={"id":project},flow={"primary":True},status=status,
                        timeline=[dict(at=t,kind=k) for t,k in events],updated=20)
        jobs = [job("a",[(1,"running"),(6,"checking"),(8,"approval"),(10,"done")]),
                job("a",[(5,"running"),(9,"done")]),
                job("b",[(1,"queue"),(4,"running"),(6,"retry"),(8,"running"),(11,"done")]),
                job("c",[(5,"running"),(6,"unknown"),(9,"checking"),(10,"done")]),
                job(None,[(0,"running")]),dict(flow={"primary":True},projectContext={"id":"old"})]
        # [4,6), [8,9), [9,10). Ending and starting together never adds a project.
        self.assertEqual(execution.project_activity(jobs, 21),
                         dict(projects=3,active=0,peak=3,overlapSeconds=4,since=None,partial=True))
        current = [job("a",[(2,"running")],"running"),job("b",[(3,"checking")],"running")]
        self.assertEqual(execution.project_activity(current, 7),
                         dict(projects=2,active=2,peak=2,overlapSeconds=4,since=7,partial=False))
        self.assertEqual(execution.project_activity(current, 9)["overlapSeconds"], 6)
        self.assertEqual(execution.project_activity([current[0],current[0]], 9)["peak"], 1)
        self.assertEqual(execution.project_activity([job("a",[(0,"running"),(3,"done")]),current[1]], 9)["peak"], 1)

    def test_followup_remaps_only_current_project_passages(self):
        def model(data, schema, stop):
            return dict(reports("첫 답 [D1]" if data["command"]=="JUNIPER" else "다음 답"), files=[], artifacts=[])
        provider=ScriptedProvider(model)
        o=self.office(provider)
        sources={"a.md":"JUNIPER", "b.md":"ORCHID"}
        project=o.save_project(None,"가","",[],sources)["id"]
        first=o.send_chat("JUNIPER",project=project,mode="question",primary=True,search_mode="off",message_id="source-0001")
        wait_for(lambda:o.jobs[first["job"]]["status"]=="done")
        def follow(n):
            row=o.send_chat("ORCHID",thread=first["thread"],target=first["job"],mode="question",
                            primary=True,search_mode="off",message_id="source-"+str(n).zfill(4))
            wait_for(lambda:o.jobs[row["job"]]["status"]=="done")
            return provider.calls[-1][1]
        data=follow(2)
        self.assertEqual([(r["id"],r["title"]) for r in data["evidence"]],[("D1","b.md"),("D2","a.md")])
        self.assertEqual(data["conversation"][0]["citationIdsForThisTask"],{"D1":"D2"})
        o.save_project(project,"가","",[],{"a.md":"변경"})
        data=follow(3)
        self.assertEqual([r["title"] for r in data["evidence"]],["b.md"])
        self.assertNotIn("citationIdsForThisTask",data["conversation"][0])
        other=o.save_project(None,"나","",[],sources)["id"]
        o.move_thread(first["thread"],other)
        data=follow(4)
        self.assertEqual([r["title"] for r in data["evidence"]],["b.md"])

    def test_unselected_restricted_file_cannot_return_through_previous_citation(self):
        provider=ScriptedProvider(lambda d,s,stop:dict(reports("자료 [D1]" if d["command"]=="JUNIPER" else "다음 답"),files=[],artifacts=[]))
        o=self.office(provider)
        project=o.save_project(None,"가","",[],{"memo.md":"JUNIPER"})["id"]
        first=o.send_chat("JUNIPER",project=project,mode="question",primary=True,search_mode="off",message_id="scope-first")
        wait_for(lambda:o.jobs[first["job"]]["status"]=="done")
        o.save_project(project,"가","",[],file_access={"memo.md":["code"]})
        row=o.send_chat("다시",thread=first["thread"],mode="question",primary=True,search_mode="off",message_id="scope-next")
        job=o.jobs[row["job"]]
        self.assertEqual(job["projectContext"]["sources"],{})
        self.assertEqual(job["evidence"]["documents"],[])
        with self.assertRaises(ValueError):
            o.resolve_answer_sources(job,"인용 [D1]")

    def test_capacity_pause_and_resume_leave_other_projects_running(self):
        releases = {k:threading.Event() for k in ("A","B","C")}
        def model(data, schema, stop):
            key=data["command"]
            while not stop.is_set() and not releases[key].wait(.02):
                pass
            return dict(reports(key),files=[],artifacts=[])
        provider=ScriptedProvider(model)
        o=self.office(provider)
        for event in releases.values():
            self.addCleanup(event.set)
        with patch.object(o,"capacity",return_value=(2,"시험")):
            jobs=[]
            for name in releases:
                project=o.save_project(None,name,"",[])["id"]
                row=o.send_chat(name,project=project,mode="question",primary=True,
                                search_mode="off",message_id="parallel-"+name)
                jobs.append(o.jobs[row["job"]])
            a,b,c=jobs
            wait_for(lambda:provider.inflight==2)
            self.assertEqual(c["status"],"queued")
            with self.assertRaises(ValueError):
                o.send_chat("중복",thread=a["thread"],mode="question",primary=True,message_id="second-task")
            o.control(a["id"],"pause")
            wait_for(lambda:c["status"]=="running")
            self.assertEqual((a["status"],b["status"]),("paused","running"))
            releases["C"].set()
            wait_for(lambda:c["status"]=="done")
            o.control(a["id"],"resume")
            wait_for(lambda:len(provider.calls)==4)
            releases["A"].set()
            releases["B"].set()
            wait_for(lambda:all(j["status"]=="done" for j in jobs))
            self.assertEqual(provider.peak,2)
            self.assertEqual([j["result"] for j in jobs],["A","B","C"])
            # The first two workers may enter the provider in either order.
            names=[d["project"]["name"] for _,d in provider.calls]
            self.assertCountEqual(names[:2],["A","B"])
            self.assertEqual(names[2:],["C","A"])
            snap=o.snapshot()
            self.assertEqual(snap["projectActivity"]["peak"],2)
            self.assertEqual(snap["projectActivity"]["active"],0)
            o.move_thread(c["thread"],None)
            self.assertEqual(o.snapshot()["projectActivity"]["projects"],3)
            o.manage_thread(c["thread"],"delete")
            self.assertEqual(o.snapshot()["projectActivity"]["projects"],2)
