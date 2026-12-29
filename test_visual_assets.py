import hashlib
import io
import unittest
from unittest.mock import patch
import loopback
import staging

class VisualAssetsTests(unittest.TestCase):
    def assets(self,optional,expected=None):
        old=staging.regular_read
        def read(fd,name):
            if name=="hero.webp":
                if optional is None:raise FileNotFoundError(name)
                return io.BytesIO(optional),len(optional)
            return old(fd,name)
        with patch.object(staging,"regular_read",side_effect=read):
            if expected is None:return loopback.load_assets()
            with patch.object(loopback,"OPTIONAL_ART_SIZE",len(expected)),patch.object(loopback,"OPTIONAL_ART_SHA256",hashlib.sha256(expected).hexdigest()):return loopback.load_assets()
    def test_optional_missing_preserves_app_and_static_preview(self):
        assets=self.assets(None)
        self.assertIn("/backend-style.css",assets)
        self.assertIn("/style.css",assets)
        self.assertNotIn("/hero.webp",assets)
        html=assets["/"][1].decode()
        self.assertIn('href="/backend-style.css"',html)
        self.assertIn('src="/backend-app.mjs"',html)
    def test_art_exact_hash_and_size_only(self):
        data=b"synthetic image fixture"
        assets=self.assets(data,data)
        self.assertEqual(assets["/hero.webp"],("image/webp",data))
        self.assertNotIn("/hero.webp",self.assets(b"changed bytes fixture!!",data))
        self.assertNotIn("/hero.webp",self.assets(data+b"extra",data))
    def test_real_published_art_if_present(self):
        assets=loopback.load_assets()
        if "/hero.webp" in assets:
            mime,payload=assets["/hero.webp"]
            self.assertEqual(mime,"image/webp")
            self.assertEqual(len(payload),loopback.OPTIONAL_ART_SIZE)
            self.assertEqual(hashlib.sha256(payload).hexdigest(),loopback.OPTIONAL_ART_SHA256)

if __name__=="__main__":unittest.main()
