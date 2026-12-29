import contextlib
import io
from pathlib import Path
import unittest
from unittest.mock import MagicMock,patch
from urllib import request,error
from email.message import Message
import download_cache as dc
import loopback

SOURCE="https://cdn.modrinth.com/data/AbCd1234/versions/V1234abc/example.jar"

class FakeResponse:
    status=200
    def __init__(self):
        self.closed=False;self.calls=[];self.headers=Message();self.headers["Content-Length"]="3"
    def geturl(self):return SOURCE
    def read1(self,n):self.calls.append(n);return b"abc"[:n]
    def __enter__(self):return self
    def __exit__(self,*_):self.closed=True

class TransportTests(unittest.TestCase):
    def test_constructor_no_proxy_or_network(self):
        with patch.object(dc.request,"build_opener",return_value=MagicMock()) as build:
            dc.HttpsArtifactTransport()
        handlers=build.call_args.args
        self.assertIsInstance(handlers[0],request.ProxyHandler)
        self.assertEqual(handlers[0].proxies,{})
        self.assertIsInstance(handlers[1],dc.NoRedirect)
        self.assertIsNone(handlers[1].redirect_request(None,None,302,"",None,SOURCE))
        self.assertIsInstance(handlers[2],request.HTTPSHandler)
    def test_get_is_fixed_and_no_credentials(self):
        transport=dc.HttpsArtifactTransport();transport.opener=MagicMock()
        resp=FakeResponse();transport.opener.open.return_value=resp
        with transport.open(SOURCE,timeout=10) as stream:
            self.assertEqual(stream.url,SOURCE)
            self.assertEqual(stream.stream.read(2),b"ab")
        self.assertTrue(resp.closed);self.assertEqual(resp.calls,[2])
        req=transport.opener.open.call_args.args[0]
        self.assertEqual(req.get_method(),"GET");self.assertEqual(req.full_url,SOURCE)
        self.assertEqual({k.lower() for k,v in req.header_items()},{"accept","accept-encoding","user-agent"})
        self.assertEqual(transport.opener.open.call_args.kwargs,{"timeout":10})
    def test_invalid_inputs_never_open(self):
        transport=dc.HttpsArtifactTransport();transport.opener=MagicMock()
        for url,timeout in ((SOURCE,0),(SOURCE,11),(SOURCE,True),(SOURCE,float("inf")),("https://evil.invalid/path",10),(SOURCE+"?token=x",10)):
            with self.subTest(url=url,timeout=timeout),self.assertRaises(dc.DownloadError):
                with transport.open(url,timeout=timeout):pass
        transport.opener.open.assert_not_called()
    def test_read_limit(self):
        stream=dc.BoundedReadStream(FakeResponse())
        for n in (0,True,dc.CHUNK+1,-1):
            with self.assertRaises(dc.DownloadError):stream.read(n)
    def test_http_redirect_not_followed_or_read(self):
        transport=dc.HttpsArtifactTransport();transport.opener=MagicMock()
        headers=Message();headers["Location"]="https://evil.invalid/file"
        body=io.BytesIO(b"redirect content")
        transport.opener.open.side_effect=error.HTTPError(SOURCE,302,"Found",headers,body)
        with transport.open(SOURCE,timeout=10) as response:
            with self.assertRaisesRegex(dc.DownloadError,"REDIRECT_DENIED"):
                dc.check_response(response,SOURCE,3,dc.RateBudget())
            self.assertEqual(body.tell(),0)
        self.assertTrue(body.closed)
        transport.opener.open.assert_called_once()

class CLITests(unittest.TestCase):
    def launch(self,args):
        with patch.object(loopback.backend,"Backend") as b,patch.object(loopback,"LocalServer") as server,patch.object(dc,"HttpsArtifactTransport") as transport,patch.object(loopback.public_metadata,"PublicClient") as client,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(loopback.main(["--root","/synthetic"]+args),0)
            return server.call_args.kwargs,transport.call_count,client.call_count
    def test_default_never_constructs_network(self):
        kw,c,p=self.launch([])
        self.assertEqual((c,p),(0,0));self.assertIsNone(kw["download_transport"])
    def test_download_flag_independent_from_metadata(self):
        kw,c,p=self.launch(["--enable-public-pack-downloads"])
        self.assertEqual((c,p),(1,0));self.assertIsNotNone(kw["download_transport"])
        kw,c,p=self.launch(["--enable-public-metadata"])
        self.assertEqual((c,p),(0,1));self.assertIsNone(kw["download_transport"])
    def test_both_flags(self):
        kw,c,p=self.launch(["--enable-public-pack-downloads","--enable-public-metadata"])
        self.assertEqual((c,p),(1,1))
        self.assertIsNotNone(kw["download_transport"]);self.assertIsNotNone(kw["public_client"])

if __name__=="__main__":unittest.main()
