import tempfile
import unittest
from pathlib import Path
import backend
import about_updates as au
import test_loopback

class PreferencesTests(unittest.TestCase):
    def test_persistent_dismissal_upgrade_preserves_profile(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"app";root.mkdir(mode=0o700)
            with backend.Backend(root) as app:
                app.save_local_profile("Synthetic")
                app.conn.execute("DROP TABLE app_preferences")
                app.conn.execute("PRAGMA user_version=2")
            with backend.Backend(root) as app:
                self.assertEqual(app.profile()["nickname"],"Synthetic")
                self.assertEqual(app.conn.execute("PRAGMA user_version").fetchone()[0],3)
                self.assertFalse(au.about(app)["star_reminder_dismissed"])
                self.assertTrue(au.dismiss(app)["star_reminder_dismissed"])
            with backend.Backend(root) as app:
                self.assertTrue(au.about(app)["star_reminder_dismissed"])

class AboutHttpTests(test_loopback.LoopbackTests):
    def test_about_endpoints(self):
        about=self.api("GET","/api/state")[1]["about"]
        self.assertEqual(about["version"],au.VERSION)
        self.assertEqual(about["links"]["official_site"],"https://sh1kami.github.io/Lumi/")
        self.assertEqual(about["links"]["preview_release"],au.REPO+"/releases/tag/v"+au.VERSION)
        self.assertEqual(about["links"]["source_zip"],au.REPO+"/archive/refs/tags/v"+au.VERSION+".zip")
        self.assertEqual(about["links"]["site_source"],au.REPO+"/tree/gh-pages")
        self.assertEqual(about["links"]["bug"],au.REPO+"/issues/new?title=%5BBug%5D%20")
        self.assertEqual(about["links"]["idea"],au.REPO+"/issues/new?title=%5BIdea%5D%20")
        self.assertFalse(about["auto_update_enabled"])
        self.assertFalse(about["star_reminder_dismissed"])
        self.assertEqual(self.api("POST","/api/star-dismiss",{},self.get_headers(auth=False))[0],401)
        self.assertEqual(self.api("POST","/api/star-dismiss",{"url":"https://elsewhere.invalid"})[0],400)
        self.assertTrue(self.api("POST","/api/star-dismiss",{})[1]["star_reminder_dismissed"])
        self.assertTrue(self.api("GET","/api/state")[1]["about"]["star_reminder_dismissed"])
        self.assertEqual(self.api("POST","/api/update-check",{}),(200,au.current_update_status()))

if __name__=="__main__":unittest.main()
