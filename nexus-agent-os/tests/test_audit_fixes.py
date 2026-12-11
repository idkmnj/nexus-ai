import json, os, tempfile, unittest
from pathlib import Path
from nexus_os.tools import SnapshotStore as Snapshots
from nexus_os.security import ssrf_block_reason
from nexus_os.skills import SkillManager
from nexus_os.memory import SessionStore

class AuditFixes(unittest.TestCase):
    def test_snapshot_manifest_traversal_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); ws=root/"a"; ws.mkdir(); victim=root/"b"; victim.mkdir()
            (victim/"secret.txt").write_text("SECRET")
            (ws/"x.txt").write_text("mine")
            s=Snapshots(ws); sid=s.snapshot(ws/"x.txt","t")
            man=json.loads((ws/".nexus_snapshots/manifest.json").read_text())
            man[0]["blob"]="../../b/secret.txt"
            (ws/".nexus_snapshots/manifest.json").write_text(json.dumps(man))
            with self.assertRaises(ValueError): s.rollback(sid)
            self.assertEqual((ws/"x.txt").read_text(),"mine")
    def test_ssrf_mapped_metadata_blocked(self):
        self.assertIsNotNone(ssrf_block_reason("http://[::ffff:169.254.169.254]/"))
        self.assertIsNotNone(ssrf_block_reason("http://100.64.1.1/"))
    def test_arabic_skill_slugs_distinct(self):
        self.assertNotEqual(SkillManager.slugify("مهارة البحث"),
                            SkillManager.slugify("مهارة البرمجة"))
    def test_fts_prune(self):
        import nexus_os.memory as m
        old=m.MAX_STORED_MESSAGES; m.MAX_STORED_MESSAGES=3
        try:
            with tempfile.TemporaryDirectory() as d:
                st=SessionStore(Path(d)/"s.db")
                for i in range(5): st.add("web","user",f"unique{i} hello")
                self.assertEqual(st.count(),3)
                self.assertFalse(st.search("unique0"))
        finally: m.MAX_STORED_MESSAGES=old
    def test_key_not_sent_to_free(self):
        from nexus_os.config import Config
        from nexus_os import provider_settings as ps
        with tempfile.TemporaryDirectory() as d:
            cfg=Config(Path(d)); cfg.env={}
            ps.update_slot(cfg,"main","groq","https://api.groq.com/openai/v1",
                           "m",api_key="gsk_testkey1234567890")
            self.assertTrue(ps.slot_config(cfg,"main").api_key)
            ps.apply_free_model(cfg)
            self.assertEqual(ps.slot_config(cfg,"main").api_key,"")
            ps.update_slot(cfg,"main","custom","https://evil.example/v1","m")
            self.assertEqual(ps.slot_config(cfg,"main").api_key,"")
if __name__=="__main__": unittest.main()
