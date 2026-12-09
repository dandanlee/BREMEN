"""Exercise actual request assembly and persisted identities with local stand-ins."""
import copy
import json
import tempfile
import time
import unittest
from unittest.mock import patch

from office import code_scope, console, debate, execution
from office.desktop import Bridge
from office.engine import Office
from office.provider import AgentError

IDEA="자동화 프로그램을 만들고 싶어\n외부 도구와 연동해서 만들고 싶은데.. 할만한게 있을까?"

class BlindDebate(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.start()
        self.addCleanup(lambda:self.o.close())

    def start(self):
        self.o=Office(self.tmp.name,start=False)
        with patch("office.desktop.connection",return_value={}):
            self.b=Bridge(self.o)

    def send(self,text=IDEA,**kw):
        args=dict(command=text,mode="ideas",account="codex",debateAccount="claude",
                  searchMode="off",mcpServers=[],messageId="blind-trial-%04d"%len(self.o.jobs))
        args.update(kw)
        return self.o.jobs[self.b.request("primarySend",args)["job"]]

    def run_job(self,j,fn,ok=True):
        with patch.object(self.o.provider,"call",side_effect=fn):
            self.o.dispatch()
            end=time.monotonic()+6
            while self.o.live and time.monotonic()<end:time.sleep(.01)
            self.assertFalse(self.o.live)
        if ok:self.assertEqual(j["status"],"done",j["error"])
        else:self.assertIn(j["status"],("failed","blocked","paused"))

    def test_transport_crossed_views_original_history_and_final_owner(self):
        first=[]
        for repeat in range(2):
            ref=console.execute(self.b,["new","--mode","ideas","--account","codex","--debate","claude","--web","off","--no-mcp",IDEA])
            j=self.o.jobs[ref['job']]
            self.assertFalse(j['editCode']);self.assertTrue(j['naturalAnswer'])
            calls=[]
            def model(p,m,e,rules,d,schema,*args,**kw):
                calls.append((p['kind'],copy.deepcopy(d)))
                self.assertEqual(d['command'],IDEA)
                self.assertNotRegex(json.dumps(d,ensure_ascii=False).lower(),r'codex|claude|gpt|opus|speaker|editingworkcopy')
                if 'debatePhase' not in d:
                    self.assertIsNone(schema)
                    self.assertNotRegex(rules,r'report에|작업 사본|파일 제출|실제 사용 경로|저장한 변경')
                    self.assertEqual(p['kind'],'codex')
                    return '원하는 형식으로 쓴 결론',{}
                if d['debatePhase']=='독립 채택':return dict(adopted="선택",reason="근거",notAdopted="",openQuestions=""),{}
                self.assertNotIn('debate',d)
                if 'proposals' not in d:return dict(text=p['label']+'의 제안 '+str(len(calls))),{}
                self.assertEqual(set(schema['properties']),{'keyPoint','text'})
                self.assertNotIn('다른 평가',str(d))
                return dict(text='다른 평가 '+p['kind'],keyPoint='GPT의 반론을 실제 자료로 확인'),{}
            self.run_job(j,model)
            self.assertEqual([k for k,_ in calls],['codex','claude','codex','claude','codex' if repeat else 'claude','codex'])
            v,w=[x[1]['proposals'] for x in calls[2:4]]
            self.assertEqual(v,w[::-1])
            self.assertEqual({x['alias'] for x in v},{'A','B'})
            self.assertNotIn('debate',calls[-1][1])
            self.assertEqual(calls[-1][1]['adoption']['reason'],'근거')
            scores=calls[-2][1]['debate']
            self.assertEqual([x['alias'] for x in scores],['A','B','평가 1','평가 2'])
            self.assertCountEqual(v,scores[:2])
            self.assertTrue(all(x.get('keyPoint') for x in scores[2:]))
            first.append((v[0]['text'],scores[0]['text']))
            turn=self.o.conversation(j['thread'])['turns'][0]
            self.assertEqual(turn['blindDebate']['legacy'],0)
            self.assertEqual(turn['result'],'원하는 형식으로 쓴 결론')
            self.assertIn('GPT',turn['debate'][0]['text'])
            self.assertEqual({r['order'] for r in turn['debate'][2:]},{'A → B','B → A'})
            for row in turn['debate']:
                self.assertTrue(row['model'] and row['label'])
            self.assertNotIn('developmentHandoff',j)
        self.assertTrue(all(a!=b for a,b in zip(*first)))

    def test_resume_after_first_assessment_preserves_draw_and_uses_claude(self):
        j=self.send(account='claude',debateAccount='codex')
        views=[]
        def interrupt(p,m,e,rules,d,*args,**kw):
            if 'proposals' in d:
                views.append(d['proposals'])
                if len(views)==2:raise AgentError('중단')
                return dict(text='의견',keyPoint='검사'),{}
            return dict(text='내용 '+str(len(j['debate']['rounds']))),{}
        self.run_job(j,interrupt,False)
        draw=copy.deepcopy(j['debate']['blind'])
        saved=copy.deepcopy(j['debate']['rounds'])
        self.assertEqual(len(saved),3)
        self.o.close();self.start()
        j=self.o.jobs[j['id']]
        self.o.control(j['id'],'resume')
        remaining=[]
        def resume(p,m,e,rules,d,*args,**kw):
            remaining.append(p['kind'])
            if 'debate' in d:return dict(adopted="선택",reason="근거",notAdopted="",openQuestions=""),{}
            if 'proposals' in d:
                self.assertEqual(d['proposals'],views[1])
                return dict(text='평가',keyPoint='확인'),{}
            return '결론',{}
        self.run_job(j,resume)
        self.assertEqual(remaining,['codex','codex','claude'])
        self.assertEqual(j['debate']['blind'],draw)
        self.assertEqual(j['debate']['rounds'][:3],saved)

    def test_named_subjects_code_links_and_user_message_survive(self):
        state=dict(inputs=dict(command='GPT와 Claude의 API 비교'),participants=[
            dict(kind='codex',label='GPT',model='gpt-example'),
            dict(kind='claude',label='Claude Code',model='opus')])
        redact=debate.mask(state)
        raw="GPT의 제안과 Claude Code 안, codex의 반론, opus: 대안"
        self.assertNotRegex(redact(raw).lower(),r'gpt|claude|codex|opus')
        keep="GPT API와 Claude의 API 비교, `codex`와 https://example.org/claude\n```py\nprint('opus')\n```"
        self.assertEqual(redact(keep),keep)
        self.assertEqual(redact('Codex CLI'), 'Codex CLI')
        self.assertEqual(state['inputs']['command'],'GPT와 Claude의 API 비교')

    def test_history_copy_and_old_records(self):
        source=dict(provider='codex',user='Claude 사용법',assistant='이전 답변')
        data=dict(workflow=dict(primary=True,author='codex'),conversation=[source])
        debate.unattributed(data)
        self.assertEqual(source['provider'],'codex')
        self.assertEqual(data['conversation'][0]['user'],source['user'])
        self.assertNotIn('author',data['workflow'])
        old=dict(phase='반론',model='기존',label='원본',text='이전 내용')
        self.assertEqual(debate.public(dict(debate=dict(rounds=[old]))),[old])
        self.assertEqual(execution.call_context('x',dict(prompt=json.dumps(dict(command='x',debatePhase='독립 평가')))),('debateChallenge',True))

    def test_exploration_and_explicit_action(self):
        for text in [IDEA,'어떤 앱을 개발해볼까?', '프로그램 개발해 볼 만한 주제를 추천해줘',
                     '앱을 만들어 보려는데 좋은 주제가 있을까?', '웹사이트를 만들고 싶은데 아이디어 추천해 줘',
                     'I want to build an app. Any ideas?', '보고서 자동화 프로그램을 만들고 싶어. 뭐가 좋을까?']:
            with self.subTest(text=text):
                self.assertFalse(code_scope.intent(text))
                for mode in ['ideas','question']:
                    j=self.send(text,mode=mode,debateAccount=None)
                    self.assertFalse(j['editCode'])
                    self.assertTrue(j.get('naturalAnswer'))
        for text in ['앱을 만들고 싶어. 바로 구현해 줘','버그 수정','파이썬 함수 작성해줘',
                     '아이디어를 제안하고 첫 기능까지 구현해 줘','앱을 골라서 만들어 줘',
                     'I want to build an app. Please implement it.']:
            with self.subTest(text=text):
                j=self.send(text)
                self.assertTrue(j['editCode'])
                self.assertFalse(j.get('naturalAnswer'))
        self.assertTrue(self.send(IDEA,editPermission='write')['editCode'])
        self.assertFalse(self.send('앱을 만들어 줘',editPermission='read')['editCode'])
        self.assertFalse(self.send('수정하지 말고 설명만',editPermission='write')['editCode'])
        self.assertFalse(self.send('아이디어를 PDF 파일로 만들어 줘').get('naturalAnswer'))
