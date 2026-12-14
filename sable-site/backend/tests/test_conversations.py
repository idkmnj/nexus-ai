import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import db, conversations

class ConversationsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        db.init(Path(cls.tmp.name))

    def test_save_restore_isolation_delete(self):
        a, b = "g_guest-aaa", "u_user-bbb"
        cid = conversations.create(a)["id"]
        conversations.append(a, cid, {"role": "me", "content": "هلا سابل، احفظ محادثتي"})
        conversations.append(a, cid, {"role": "ai", "content": "هلا بيك! انحفظت.",
                                      "who": {"glyph": "◆", "bg": "#444", "label": "local"}})
        got = conversations.get(a, cid)
        self.assertEqual(got["conversation"]["title"], "هلا سابل، احفظ محادثتي")
        self.assertEqual([m["role"] for m in got["messages"]], ["me", "ai"])
        self.assertEqual(got["messages"][1]["who"]["label"], "local")
        self.assertEqual(conversations.list_conversations(a)["total"], 1)
        # isolation: other user cannot read, append, or delete
        for fn in (lambda: conversations.get(b, cid),
                   lambda: conversations.append(b, cid, {"role": "me", "content": "x"}),
                   lambda: conversations.delete(b, cid)):
            with self.assertRaises(KeyError):
                fn()
        self.assertEqual(conversations.list_conversations(b)["total"], 0)
        # bad role / empty rejected
        with self.assertRaises(ValueError):
            conversations.append(a, cid, {"role": "system", "content": "x"})
        with self.assertRaises(ValueError):
            conversations.append(a, cid, {"role": "me", "content": "  "})
        # delete + delete_all
        cid2 = conversations.create(a)["id"]
        conversations.append(a, cid2, {"role": "me", "content": "ثانية"})
        self.assertTrue(conversations.delete(a, cid)["ok"])
        self.assertEqual(conversations.delete_all(a)["deleted"], 1)
        self.assertEqual(conversations.list_conversations(a)["total"], 0)

if __name__ == "__main__":
    unittest.main()
