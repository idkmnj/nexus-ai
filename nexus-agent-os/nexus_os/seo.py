"""Public SEO surface: only the landing page is indexable.

Private/API/auth routes are disallowed in robots.txt and carry
X-Robots-Tag: noindex. No user data, sessions or tokens ever appear
in robots/sitemap/meta (static strings + SITE_URL only).
"""
import os, html
from urllib.parse import urlparse

TITLE="NEXUS Agent OS — وكيل ذكاء اصطناعي ذاتي بذاكرة ومهارات"
DESC="منصة NEXUS Agent: وكيل ذكاء اصطناعي بذاكرة ومهارات وأدوات وفريق بوتات وعمل بالخلفية، بمسار API أو محلي، وعزل كامل لكل مستخدم."
PRIVATE=("/api/","/v1/","/assets/","/healthz","/readyz")

def site_url():
    u=(os.environ.get("SITE_URL") or "").strip().rstrip("/")
    p=urlparse(u)
    return u if p.scheme in ("https","http") and p.netloc and not p.query and not p.fragment else ""

def meta_tags():
    u=site_url(); canon=f'<link rel="canonical" href="{html.escape(u)}/">' if u else ""
    ogurl=f'<meta property="og:url" content="{html.escape(u)}/">' if u else ""
    img=f'<meta property="og:image" content="{html.escape(u)}/assets/identity.jpg">' if u else ""
    return (f'<meta name="description" content="{DESC}">'
      '<meta name="robots" content="index,follow">'
      f'{canon}<meta property="og:type" content="website">'
      f'<meta property="og:title" content="{TITLE}">'
      f'<meta property="og:description" content="{DESC}">{ogurl}{img}'
      '<meta name="twitter:card" content="summary_large_image">'
      f'<meta name="twitter:title" content="{TITLE}">'
      f'<meta name="twitter:description" content="{DESC}">')

def robots():
    u=site_url(); lines=["User-agent: *","Allow: /$"]
    lines+=[f"Disallow: {p}" for p in PRIVATE]
    if u: lines.append(f"Sitemap: {u}/sitemap.xml")
    return "\n".join(lines)+"\n"

def sitemap():
    u=site_url() or ""
    loc=f"{u}/" if u else "/"
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
      '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
      f'<url><loc>{html.escape(loc)}</loc><changefreq>weekly</changefreq>'
      '<priority>1.0</priority></url></urlset>\n')
