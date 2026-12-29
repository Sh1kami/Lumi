import json
import unittest
import tempfile
from pathlib import Path
import about_updates as au
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

class SignedTests(unittest.TestCase):
    def setUp(self):
        self.key=Ed25519PrivateKey.generate()
        self.pub=self.key.public_key().public_bytes_raw()
        self.now=1000
        self.fields={"schema":1,"repository":"Sh1kami/Lumi","version":"0.1.0-dev-preview.2","platform":"windows-x86_64","channel":"preview","issued":900,"expires":1100,"filename":"Lumi-0.1.0-dev-preview.2-windows-x86_64.msi","size":10,"sha256":"a"*64}
    def signed(self,obj=None,raw=None):
        raw=raw if raw is not None else json.dumps(self.fields if obj is None else obj).encode()
        return au.SignedMetadata(raw,self.key.sign(raw))
    def check(self,metadata=None,**kw):
        return au.check_signed(metadata or self.signed(),key=self.pub,clock=lambda:self.now,**kw)
    def test_default_closed(self):
        with self.assertRaises(au.UpdateError):au.check_signed(self.signed(),clock=lambda:self.now)
        self.assertFalse(au.current_update_status()["installable"])
    def test_signed_description_only(self):
        result=self.check()
        self.assertEqual(result["status"],"signed-metadata-only")
        self.assertFalse(result["installable"])
        self.assertEqual(result["download_url"],au.REPO+"/releases/download/v0.1.0-dev-preview.2/"+self.fields["filename"])
    def test_tamper(self):
        m=self.signed()
        with self.assertRaises(au.UpdateError):self.check(au.SignedMetadata(m.payload+b" ",m.signature))
    def test_wrong_key(self):
        self.pub=Ed25519PrivateKey.generate().public_key().public_bytes_raw()
        with self.assertRaises(au.UpdateError):self.check()
    def test_wrong_repository_platform_channel(self):
        for k,v in (("repository","someone/other"),("platform","linux"),("channel","stable")):
            with self.subTest(k=k),self.assertRaises(au.UpdateError):self.check(self.signed({**self.fields,k:v}))
    def test_untrusted_url_and_filename(self):
        for f in ({"url":"https://elsewhere.invalid"}, {"filename":"../bad.msi"}):
            with self.assertRaises(au.UpdateError):self.check(self.signed({**self.fields,**f}))
    def test_expired_future_or_overlong(self):
        for f in ({"expires":1000},{"issued":1001},{"expires":900+au.MAX_AGE+1}):
            with self.assertRaises(au.UpdateError):self.check(self.signed({**self.fields,**f}))
    def test_replay_no_newer(self):
        self.assertEqual(self.check(current="0.1.0-dev-preview.2")["status"],"no-newer-signed-version")
        self.assertEqual(self.check(current="0.2.0")["status"],"no-newer-signed-version")
    def test_numeric_preview_order(self):
        self.assertLess(au.version_key("0.1.0-dev-preview.2"),au.version_key("0.1.0-dev-preview.10"))
    def test_invalid_version(self):
        for v in ("v0.1.0","0.01.0","0.1.0-evil","0.1.0-dev-preview.2/"):
            with self.assertRaises(au.UpdateError):au.version_key(v)
    def test_bounds(self):
        for obj in ({"size":True},{"size":0},{"size":2*1024**3+1},{"sha256":"bad"}):
            with self.assertRaises(au.UpdateError):self.check(self.signed({**self.fields,**obj}))
        with self.assertRaises(au.UpdateError):self.check(self.signed(raw=b" "*8193))
    def test_duplicate(self):
        with self.assertRaises(au.UpdateError):self.check(self.signed(raw=b'{"schema":1,"schema":1}'))

if __name__=="__main__":unittest.main()
