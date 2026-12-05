"""Windows JSON reuse and ordinary IMAGE batch regressions without a model."""
import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np
from PIL import Image

import test_nodes as fixture
from test_nodes import core, nodes
from test_audit_round2 import idle_status

BOM = '\ufeff'
SCHEMA = {'type': 'object', 'properties': {'caption': {'type': 'string'}}, 'required': ['caption']}
CONNECTION = core.Connection('fixture')


def picture(url):
    return Image.open(io.BytesIO(base64.b64decode(url.split(',',1)[1])))


@contextmanager
def chat_fixture():
    """Use the real node request path; the local loopback server only returns fixture messages."""
    received = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def response(self, value):
            raw = (BOM + json.dumps(value, ensure_ascii=False)).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        def do_GET(self):
            if self.path != '/v1/status':
                return self.send_error(404)
            self.response(idle_status(vision={'enabled':True}))
        def do_POST(self):
            if self.path != '/v1/chat/completions':
                return self.send_error(404)
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            received.append(payload)
            content = f'answer {len(received)}'
            self.response({'model':payload['model'],'choices':[{'message':{'content':content,'reasoning_content':'separate'}}],
                           'usage':{'completion_tokens':len(received)}})
    with tempfile.TemporaryDirectory(prefix='Strata BOM audit ') as root, mock.patch.object(core,'HOME',Path(root)):
        server = ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            core.save_profile('fixture',{'mode':'external','url':f'http://127.0.0.1:{server.server_port}'})
            yield received
        finally:
            server.shutdown()
            thread.join(5)
            server.server_close()


class SeventeenthAudit(unittest.TestCase):
    def test_r11_extract_reuses_utf8_bom_storyboard_json_as_text_list(self):
        text = BOM + json.dumps({'镜头':[{'描述':'开始'},{'描述':'结束'}]},ensure_ascii=False)
        value, items, linked = nodes.StrataExtract().run(text,'/镜头','描述','array')
        self.assertEqual(json.loads(value),[{'描述':'开始'},{'描述':'结束'}])
        self.assertEqual(items,['开始','结束'])
        self.assertEqual(linked,items)

    def test_r12_number_accepts_a_bom_bearing_fixture_without_changing_the_value(self):
        self.assertEqual(nodes.StrataNumber().run(BOM+'{"shots":[{"duration":1.75}]}','/shots/0/duration'),(1.75,))

    def test_r13_real_local_text_request_preserves_bom_history_and_reasoning(self):
        with chat_fixture() as seen:
            response = nodes.StrataText().run(CONNECTION,'新问题','system',BOM+'[{"role":"assistant","content":"旧回答"}]',seed=24)
            self.assertEqual(response[:2],('answer 1','separate'))
            self.assertEqual(json.loads(response[2]),{'completion_tokens':1})
            self.assertEqual([m['content'] for m in seen[0]['messages']],['system','旧回答','新问题'])
            self.assertEqual(seen[0]['seed'],24)

    def test_r14_vision_transmits_rgb_alpha_composite_with_bom_schema(self):
        images = fixture.Images.Tensor(np.zeros((1,320,240,4),dtype=np.float32))
        with mock.patch.object(core,'generate',return_value=[('{"caption":"white"}','reason','{}')]) as generate:
            result=nodes.StrataImage().run(CONNECTION,images,question='what?',schema=BOM+json.dumps(SCHEMA),max_pixels=65536)
        request=generate.call_args.args[1][0]
        self.assertEqual(result[:2],('{"caption":"white"}','reason'))
        self.assertEqual(request['response_format']['json_schema']['schema'],SCHEMA)
        item=request['messages'][-1]['content']
        self.assertEqual(item[0],{'type':'text','text':'what?'})
        with picture(item[1]['image_url']['url']) as image:
            self.assertLessEqual(image.width*image.height,65536)
            self.assertEqual(image.mode,'RGB')
            self.assertEqual(image.getpixel((0,0)),(255,255,255))

    def test_r15_structured_schema_from_windows_text_keeps_validation_and_usage(self):
        with mock.patch.object(core,'generate',return_value=[('{"caption":"ok"}','','{"completion_tokens":3}')]) as generate:
            data,prompts,typed,usage=nodes.StrataStructured().run(CONNECTION,'input',schema=BOM+json.dumps(SCHEMA))
        self.assertEqual(json.loads(data),{'caption':'ok'})
        self.assertEqual((prompts,typed),([],[]))
        self.assertEqual(json.loads(usage),{'completion_tokens':3})
        self.assertEqual(generate.call_args.args[1][0]['response_format']['json_schema']['schema'],SCHEMA)

    def test_r16_connection_loads_windows_saved_profile_without_exposing_fields(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(core,'HOME',Path(root)):
            p=core.profile_path('fixture');p.parent.mkdir()
            p.write_text(json.dumps({'mode':'external','url':'http://127.0.0.1:1234','api_key':'local-fixture'}),encoding='utf-8-sig')
            result=nodes.StrataConnection().run('fixture')
            self.assertEqual(result[0].profile,'fixture')
            self.assertNotIn('local-fixture',repr(result))
            self.assertEqual(core.read_profile('fixture')['api_key'],'local-fixture')

    def test_r17_parse_bom_output_without_relaxing_local_schema_validation(self):
        self.assertEqual(nodes.validated(BOM+'{"caption":"visible"}',SCHEMA),{'caption':'visible'})
        with self.assertRaises(nodes.StructuredOutputError):
            nodes.validated(BOM+'{"caption":42}',SCHEMA)

    def test_r18_a_single_starting_bom_is_the_only_format_change(self):
        for text in (BOM+BOM+'{}',' '+BOM+'{}',BOM+'{"x":1,"x":2}',BOM+'{"n":1e999}',BOM+'{"x":"\\uD800"}'):
            with self.subTest(text=text),self.assertRaisesRegex(core.StrataError,'Invalid JSON'):
                core.json_loads(text)
        marker='before'+BOM+'after'
        self.assertEqual(core.json_loads('{"caption":"'+marker+'"}'),{'caption':marker})

    def test_r19_http_bom_bytes_and_plain_json_are_unchanged(self):
        self.assertEqual(core.json_loads((BOM+'{"标记":"图片"}').encode('utf-8')),{'标记':'图片'})
        self.assertEqual(core.json_loads(' \r\n [1, true, "文字"] '),[1,True,'文字'])

    def test_r20_real_local_image_batch_preserves_order_rgb_and_pair_usage(self):
        image_input=np.zeros((2,4,8,3),dtype=np.float32)
        image_input[0,:,:,0]=1
        image_input[1,:,:,2]=1
        with chat_fixture() as seen:
            outputs, paired, linked = nodes.StrataImageBatch().run(CONNECTION,fixture.Images.Tensor(image_input),question='describe')
            self.assertEqual(outputs,['answer 1','answer 2'])
            self.assertEqual(outputs,linked)
            self.assertEqual([row['usage']['completion_tokens'] for row in json.loads(paired)],[1,2])
            self.assertEqual([row['reasoning'] for row in json.loads(paired)],['separate','separate'])
            colors=[]
            for request in seen:
                content=request['messages'][-1]['content']
                self.assertEqual(content[0],{'type':'text','text':'describe'})
                self.assertEqual(len(content),2)
                with picture(content[1]['image_url']['url']) as image:
                    self.assertEqual(image.size,(8,4))
                    colors.append(image.getpixel((0,0)))
            self.assertEqual(colors,[(255,0,0),(0,0,255)])
