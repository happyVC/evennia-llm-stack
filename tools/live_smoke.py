"""Explicit real-model smoke using synthetic fixtures and a fresh ephemeral host."""
import argparse
import hashlib
import json
from pathlib import Path
import time
from test_stack import ROOT, isolated_host


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', required=True)
    parser.add_argument('--base-url', default='http://127.0.0.1:1234/v1')
    parser.add_argument('--output', required=True)
    parser.add_argument('--states', default='Chat,Life,Combat,plan,consolidate,reflect')
    parser.add_argument('--max-tokens', type=int, default=2048)
    parser.add_argument('--thinking-budget', type=int)
    args = parser.parse_args()
    output = Path(args.output).resolve()
    with isolated_host():
        from django.core.management import call_command
        call_command('migrate', interactive=False, verbosity=0)
        from django.test import override_settings
        from twisted.internet.defer import inlineCallbacks
        from twisted.internet.task import react
        from evennia.utils.create import create_object
        from agency.models import AgencyProfile
        from cognition.tests import FixtureHost
        from cognition.service import enqueue
        from cognition.scheduler import process
        from llmagent.host_runtime import StrictHostClient, request
        from llmagent.registry import ResolvedLLMConfig
        from llmagent.diagnostics import recent
        from llmstore.runtime import Entry, Binding, ContextEngine
        config = ResolvedLLMConfig(purpose='stack.v080.smoke', endpoint_key='local', preset_key='smoke',
            adapter_key='openai_compatible', base_url=args.base_url, model=args.model, api_key='',
            timeout=120, max_tokens=args.max_tokens, response_format='none',
            provider_options={'temperature':0.1, **({'thinking_budget_tokens':args.thinking_budget} if args.thinking_budget is not None else {})},
            prompt_suffix='', source='explicit-live-smoke')
        FixtureHost.model_config = lambda self: config
        report = {'verified':False, 'model':args.model, 'scope':'synthetic neutral host, no gameplay project',
                  'requests':[], 'rules_fallback':False, 'host_world_actions':0}
        class RecordingClient(StrictHostClient):
            def _decode_response(self, body, status_code, requested_response_format):
                data = json.loads(body.decode('utf-8'))
                choice = (data.get('choices') or [{}])[0]
                message = choice.get('message', {})
                report.setdefault('responses', []).append({'status_code':status_code,
                    'finish_reason':choice.get('finish_reason'), 'content_chars':len(message.get('content') or ''),
                    'reasoning_chars':len(message.get('reasoning_content') or ''), 'usage':data.get('usage')})
                try:
                    return super()._decode_response(body,status_code,requested_response_format)
                except Exception as error:
                    report['responses'][-1]['error'] = f'{type(error).__name__}: {error}'[:500]
                    raise
        FixtureHost.model_client = lambda self: RecordingClient()
        requested_states = args.states.split(',')
        if set(requested_states) - {'Chat','Life','Combat','plan','consolidate','reflect'}:
            raise ValueError('Unknown smoke state')
        report['source_sha256'] = {str(path.relative_to(ROOT)).replace('\\','/'):hashlib.sha256(path.read_bytes()).hexdigest()
            for folder in ('evennia_cognition','evennia_llmagent','evennia_llmstore','evennia_limbic')
            for path in (ROOT/'components'/folder).rglob('*.py') if '__pycache__' not in path.parts}

        @inlineCallbacks
        def run(reactor):
            started = time.monotonic()
            try:
                actor = 'traveller'
                source = {'persona':[Entry('persona:traveller','persona',actor,'You are a quiet traveller. Speak Chinese.',
                                           'fixture',access=(actor,))],
                          'scene':[Entry('scene:gate','scene','gate','You see a closed gate. You have not opened it.', 'fixture')]}
                options = dict(engines={'persona':ContextEngine('persona',(Binding(key='persona:traveller'),)),
                                       'scene':ContextEngine('scene')},
                    states={state:('persona','scene') for state in ('Life','Chat','Combat')},
                    budgets={'persona':500,'scene':500,'operations':800},capacity=16384,safety=1024,wrapper=1024)
                for state in ('Chat','Life','Combat'):
                    if state not in requested_states:
                        continue
                    proposal = yield request(config,state=state,actor=actor,sources=source.__getitem__,context_options=options,
                        output='text' if state=='Chat' else 'choice',choices=[{'action':'observe','target':'gate'},{'action':'wait'}],
                        system='Please briefly acknowledge the closed gate. Do not claim that you opened it.' if state=='Chat' else '', client=RecordingClient())
                    report['requests'].append({'state':state,'text':proposal.text,'choice':proposal.choice})
                room = create_object('evennia.objects.objects.DefaultRoom', key='Neutral smoke room', nohome=True)
                npc = create_object('evennia.objects.objects.DefaultCharacter', key='Neutral smoke traveller', home=room, location=room)
                AgencyProfile.objects.create(npc=npc,goal_text='Observe the gate',goal_status='active')
                npc.db.test_facts = [{'id':1,'tick':1,'text':'The gate was closed when I observed it.'}]
                for kind in ('plan','consolidate','reflect'):
                    if kind not in requested_states:
                        continue
                    req = enqueue(npc,kind=kind,source_ref='smoke:'+kind,cutoff_tick=1)
                    yield process(req.pk)
                    req.refresh_from_db()
                    if req.status not in {'committed','noop'}:
                        raise RuntimeError(f'{kind}: {req.status}: {req.error}')
                    report['requests'].append({'state':kind,'status':req.status,'memory_count':len(req.committed_memory_ids),
                                               'result':req.result_json})
                report['submission_attempts'] = len(recent())
                report['verified'] = True
            finally:
                report['submission_records'] = recent()
                report['seconds'] = round(time.monotonic()-started,2)
                output.parent.mkdir(parents=True,exist_ok=True)
                output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
                print(json.dumps({k:report[k] for k in ('verified','model','seconds')},ensure_ascii=False))

        with override_settings(COGNITION_ENABLED=True, COGNITION_HOST_ADAPTER='cognition.tests.FixtureHost',
                               COGNITION_CONTEXT_CAPACITY=16384):
            react(run)

if __name__ == '__main__':
    main()
