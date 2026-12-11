import os, unittest
from unittest.mock import patch
from nexus_os import seo
class Seo(unittest.TestCase):
 def test_robots_private(self):
  with patch.dict(os.environ,{"SITE_URL":"https://example.com"}):
   r=seo.robots(); self.assertIn("Disallow: /api/",r); self.assertIn("Disallow: /v1/",r)
   self.assertIn("Sitemap: https://example.com/sitemap.xml",r)
   s=seo.sitemap(); self.assertIn("<loc>https://example.com/</loc>",s)
   self.assertNotIn("/api",s); m=seo.meta_tags()
   self.assertIn('rel="canonical" href="https://example.com/"',m); self.assertIn("og:title",m)
 def test_bad_site_url(self):
  with patch.dict(os.environ,{"SITE_URL":"javascript:alert(1)"}):
   self.assertEqual(seo.site_url(),""); self.assertNotIn("canonical",seo.meta_tags())
 def test_no_secrets(self):
  for x in (seo.robots(),seo.sitemap(),seo.meta_tags()):
   self.assertNotIn("token",x.lower()); self.assertNotIn("DATABASE_URL",x)
if __name__=="__main__": unittest.main()
