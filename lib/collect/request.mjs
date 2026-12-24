// What a request tells about the visitor: bot or not, browser, system, device, country. The address is read in lib/proxy.mjs.

const BOT = /bot|crawl|spider|slurp|preview|headless|phantom|puppeteer|playwright|selenium|lighthouse|pingdom|uptime|monitor|curl|wget|python|axios|node-fetch|undici|go-http|java\/|okhttp|httpclient|facebookexternalhit|embedly|whatsapp\/|telegrambot|discordbot|gptbot|chatgpt-user|claudebot|perplexitybot|bytespider|ahrefs|semrush|mj12|dotbot|petalbot/i;
export const isBot = (ua) => !ua || BOT.test(ua);

/** Browser, system and device from the user agent (enough for charts, not a full parser). Their labels are in lib/words.mjs. */
export function device(ua, width = 0) {
  const u = ua || '';
  const browser =
    /Instagram/.test(u) ? 'Instagram' : /FBAN|FBAV|FB_IAB/.test(u) ? 'Facebook' : /TikTok|musical_ly|Bytedance/i.test(u) ? 'TikTok'
    : /Telegram/i.test(u) ? 'Telegram' : /Edg/.test(u) ? 'Edge' : /OPR\/|Opera/.test(u) ? 'Opera' : /SamsungBrowser/.test(u) ? 'Samsung'
    : /Firefox|FxiOS/.test(u) ? 'Firefox' : /CriOS|Chrome\//.test(u) ? 'Chrome' : /Safari\//.test(u) ? 'Safari' : 'other';
  const os =
    /iPhone|iPad|iPod/.test(u) ? 'iOS' : /Android/.test(u) ? 'Android' : /Mac OS X|Macintosh/.test(u) ? 'macOS'
    : /Windows/.test(u) ? 'Windows' : /CrOS/.test(u) ? 'ChromeOS' : /Linux/.test(u) ? 'Linux' : 'other';
  const kind = /iPad|Tablet/.test(u) || (/Android/.test(u) && !/Mobile/.test(u)) ? 'tablet'
    : /Mobi|iPhone|Android/.test(u) || (width && width < 700) ? 'mobile' : 'desktop';
  return { browser, os, device: kind };
}

/** Country, region and city, from the headers Cloudflare or Vercel add. They only feed charts, so TRUST_PROXY does not apply. */
export function geo(headers) {
  const h = (n) => {
    const v = headers[n];
    if (!v) return null;
    try {
      return decodeURIComponent(String(v)).slice(0, 80);
    } catch {
      return String(v).slice(0, 80);
    }
  };
  const country = h('cf-ipcountry') || h('x-vercel-ip-country'); // two letters. A site without such a proxy leaves the visitor free to write it
  return {
    country: /^[A-Z]{2}$/.test(country ?? '') && country !== 'XX' ? country : null,
    region: h('cf-region') || h('x-vercel-ip-country-region'),
    city: h('cf-ipcity') || h('x-vercel-ip-city'),
  };
}
