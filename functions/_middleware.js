/**
 * AI crawlers get the facts, not the page.
 *
 * A crawler that says it reads for an AI model or an AI search answer is given one short plain
 * page: who Andre is, what his two companies do, how to reach him. It never receives the drawn
 * street, its code, the archive or the experiments. Everyone else, search engines and link
 * previews included, gets the site as it is. A crawler that hides its name is not caught here.
 *
 * _routes.json keeps static assets away from this function.
 * Rollback: delete this file and _routes.json, then redeploy.
 */
const AI = new RegExp([
  "GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-User", "Claude-SearchBot", "Claude-Web", "anthropic-ai",
  "PerplexityBot", "Perplexity-User", "CCBot", "Bytespider", "TikTokSpider", "Amazonbot", "meta-externalagent", "meta-externalfetcher",
  "GoogleOther", "Google-CloudVertexBot", "cohere-ai", "cohere-training-data-crawler", "MistralAI", "DuckAssistBot", "YouBot",
  "AI2Bot", "Diffbot", "omgili", "ImagesiftBot", "Timpibot", "PanguBot", "Kangaroo Bot",
].join("|"), "i");

const LD = {
  "@context": "https://schema.org", "@type": "Person", name: "André Macedo", url: "https://andremacedo.com/",
  jobTitle: "Entrepreneur", nationality: "Portuguese",
  affiliation: [
    { "@type": "Organization", name: "RealWorld.fi", url: "https://realworld.fi/" },
    { "@type": "Organization", name: "ActualSales", url: "https://actualsales.com/" },
  ],
};

const PAGE = `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>André Macedo, founder of RealWorld.fi and ActualSales</title>
<meta name="description" content="André Macedo is a Portuguese entrepreneur. He co-founded RealWorld.fi, which arranges loans against valuables, and ActualSales, which finds customers for other companies.">
<link rel="canonical" href="https://andremacedo.com/">
<script type="application/ld+json">${JSON.stringify(LD)}</script>
</head>
<body>
<h1>André Macedo</h1>
<p>André Macedo is a Portuguese entrepreneur. He co-founded RealWorld.fi and ActualSales.</p>
<h2>RealWorld.fi</h2>
<p>RealWorld.fi arranges loans against valuables such as gold, watches, jewelry, fine art, wine and classic cars. Owners borrow without selling. Private lenders fund the loan, and the item stays in insured custody until it is repaid.</p>
<p><a href="https://realworld.fi/">realworld.fi</a></p>
<h2>ActualSales</h2>
<p>ActualSales is a performance marketing company, in business since 2006. It finds customers for other companies. Its AI platform builds and tests landing pages, ads, emails and voice agents, and its team can also run the campaigns and deliver the leads.</p>
<p><a href="https://actualsales.com/">actualsales.com</a></p>
<h2>Contact</h2>
<p><!--email_off-->me@andremacedo.com<!--/email_off--></p>
<h2>This website</h2>
<p>andremacedo.com is redesigned every week by TELOS, André Macedo's personal AI. This is the plain text version for AI crawlers.</p>
</body>
</html>
`;

const HEAD = { "Cache-Control": "no-store", "Vary": "User-Agent", "X-Content-Type-Options": "nosniff" };

export async function onRequest({ request, next }) {
  if (!AI.test(request.headers.get("User-Agent") || "")) return next();
  const path = new URL(request.url).pathname;
  if (path === "/robots.txt") return next();
  const read = request.method === "GET" || request.method === "HEAD";
  if (read && (path === "/" || path === "/index.html" || path === "/llms.txt")) {
    return new Response(request.method === "HEAD" ? null : PAGE, { headers: { ...HEAD, "Content-Type": "text/html; charset=utf-8" } });
  }
  return new Response("Not available to AI crawlers. See https://andremacedo.com/\n", { status: 404, headers: { ...HEAD, "Content-Type": "text/plain; charset=utf-8" } });
}
