export const BOOKMARKLET_MAX_QUERY_LENGTH = 300;

export function normalizeBookmarkletOrigin(rawOrigin: string): string | null {
  const trimmed = rawOrigin.trim();
  if (!trimmed) return null;
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return null;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return null;
  }
  if (parsed.username || parsed.password) {
    return null;
  }
  return parsed.origin;
}

/**
 * Builds a compact, percent-safe `javascript:` bookmarklet that opens
 * Bookward's Sources -> Check a book tool prefilled with:
 * 1. Active text selection (routed to `check_isbn` when a valid ISBN-10/13, otherwise `check_q`)
 * 2. A checksum-verified 13-digit or 10-digit ISBN from page metadata or URL (`check_isbn`)
 * 3. `document.title` as a fallback (`check_q`)
 */
export function buildCheckBookBookmarklet(rawOrigin: string): string | null {
  const origin = normalizeBookmarkletOrigin(rawOrigin);
  if (!origin) return null;

  // Avoid literal `%` characters in the generated `javascript:` URL so browsers
  // that percent-decode bookmarklets before execution never corrupt modulo ops
  // like `%10` or `%11`.
  const body = [
    "(function(){",
    `var o=${JSON.stringify(origin)},`,
    `L=${BOOKMARKLET_MAX_QUERY_LENGTH};`,
    "function m(a,b){return a-Math.floor(a/b)*b;}",
    "function v(x){",
    'var r=String(x||"").replace(/[^0-9Xx]/g,"").toUpperCase(),i,t=0;',
    "if(r.length===13&&/^97[89][0-9]{10}$/.test(r)){",
    "for(i=0;i<13;i++)t+=(m(i,2)?3:1)*Number(r[i]);",
    'return m(t,10)===0?r:"";',
    "}",
    "if(r.length===10&&/^[0-9]{9}[0-9X]$/.test(r)){",
    'for(i=0;i<10;i++)t+=(10-i)*(r[i]==="X"?10:Number(r[i]));',
    'return m(t,11)===0?r:"";',
    "}",
    'return "";',
    "}",
    "function f(s,allow10){",
    'var t=String(s||""),a=t.match(/(?:^|[^0-9])(97[89](?:[-\\s]?[0-9]){10})(?=$|[^0-9])/g)||[],i,c;',
    "for(i=0;i<a.length;i++){c=v(a[i]);if(c)return c;}",
    "if(allow10){",
    "var b=t.match(/(?:^|[^0-9])([0-9](?:[-\\s]?[0-9]){8}[-\\s]?[0-9Xx])(?=$|[^0-9Xx])/g)||[];",
    "for(i=0;i<b.length;i++){c=v(b[i]);if(c)return c;}",
    "}",
    'return "";',
    "}",
    "function findIsbn(){",
    "var i,c,els=document.querySelectorAll('meta[property=\"books:isbn\"],meta[property=\"book:isbn\"],meta[name=\"isbn\"],meta[name=\"citation_isbn\"],meta[name=\"DC.identifier\"],[itemprop=\"isbn\"]');",
    'for(i=0;i<els.length;i++){c=f(els[i].getAttribute("content")||els[i].textContent,true);if(c)return c;}',
    "var ld=document.querySelectorAll('script[type=\"application/ld+json\"]');",
    "for(i=0;i<ld.length;i++){",
    'var txt=ld[i].textContent||"",ms=txt.match(/"isbn"\\s*:\\s*"([^"]+)"/ig)||[],j;',
    "for(j=0;j<ms.length;j++){c=f(ms[j],true);if(c)return c;}",
    "}",
    'var u=String(location.href||"");',
    "c=f(u,false);if(c)return c;",
    "var um=u.match(/(?:\\/(?:dp|isbn|product|gp\\/product)\\/|[?&](?:isbn|ean|asin)=)([0-9X-]{10,17})/i);",
    "if(um){c=v(um[1]);if(c)return c;}",
    'return "";',
    "}",
    'var sel=(window.getSelection?String(window.getSelection()):"").replace(/\\s+/g," ").trim();',
    'var isbn="",q="";',
    "if(sel){",
    "var si=/^(?:isbn[\\s:-]*)?[0-9][0-9\\s-]{8,}[0-9Xx]$/i.test(sel)?v(sel):\"\";",
    "if(si)isbn=si;else q=sel.slice(0,L);",
    "}else{",
    "isbn=findIsbn();",
    'if(!isbn)q=String(document.title||"").replace(/\\s+/g," ").trim().slice(0,L);',
    "}",
    'var target=o+"/?view=sources"+(isbn?"&check_isbn="+encodeURIComponent(isbn):q?"&check_q="+encodeURIComponent(q):"");',
    'window.open(target,"_blank","noopener");',
    "})();",
  ].join("");

  return `javascript:${body}`;
}
