// Where a visitor comes from: a source name (google, youtube, chatgpt, telegram...) and its family (channel).
// The tracker has the same lists (public/t.js): change both together.
import { W } from './words.mjs';

export const AI = [
  ['chatgpt', 'ChatGPT', /(^|\.)chatgpt\.com$|^chat\.openai\.com$|^chatgpt$|^openai$/],
  ['perplexity', 'Perplexity', /(^|\.)perplexity\.ai$|^perplexity$/],
  ['gemini', 'Gemini', /^gemini\.google\.com$|^bard\.google\.com$|^gemini$/],
  ['claude', 'Claude', /^claude\.ai$|^claude$/],
  ['copilot', 'Copilot', /^copilot\.microsoft\.com$|^copilot$/],
  ['mistral', 'Le Chat', /^chat\.mistral\.ai$|^mistral$/],
  ['deepseek', 'DeepSeek', /(^|\.)deepseek\.com$|^deepseek$/],
  ['grok', 'Grok', /^grok\.com$|^grok$/],
];

// Referrer host -> source. AI first: gemini.google.com is not Google search.
export const HOSTS = [
  [/youtube\.|youtu\.be/, 'youtube'],
  [/instagram\./, 'instagram'],
  [/tiktok\./, 'tiktok'],
  [/twitter\.|^t\.co$|^x\.com$/, 'x'],
  [/facebook\.|fb\.com|fb\.me/, 'facebook'],
  [/^mail\.google\./, 'gmail'],
  [/google\./, 'google'],
  [/bing\.com/, 'bing'],
  [/duckduckgo/, 'duckduckgo'],
  [/(^|\.)yahoo\./, 'yahoo'],
  [/ecosia\./, 'ecosia'],
  [/search\.brave\.com/, 'brave'],
  [/linkedin\.|lnkd\.in/, 'linkedin'],
  [/discord\.|discordapp/, 'discord'],
  [/^t\.me$|telegram\./, 'telegram'],
  [/snapchat\./, 'snapchat'],
  [/reddit\./, 'reddit'],
  [/twitch\./, 'twitch'],
  [/threads\.(net|com)/, 'threads'],
  [/whatsapp\.|^wa\.me$/, 'whatsapp'],
  [/pinterest\./, 'pinterest'],
  [/news\.ycombinator\.com/, 'hackernews'],
  [/producthunt\.com/, 'producthunt'],
  [/github\.com/, 'github'],
  [/outlook\.(live|office)\.com/, 'outlook'],
];

// In-app browsers send no referrer: they are recognised by their user agent.
export const APPS = [
  [/Telegram/i, 'telegram'],
  [/Instagram/i, 'instagram'],
  [/Threads|Barcelona/i, 'threads'],
  [/FBAN|FBAV|FB_IAB|FBIOS|\bFB4A\b/, 'facebook'],
  [/musical_ly|BytedanceWebview|TikTok/i, 'tiktok'],
  [/Snapchat/i, 'snapchat'],
  [/LinkedInApp/i, 'linkedin'],
  [/Discord/i, 'discord'],
  [/Twitter|TwitterAndroid/i, 'x'],
  [/WhatsApp/i, 'whatsapp'],
];

export function aiKey(value) {
  const v = String(value || '').trim().toLowerCase().replace(/^www\./, '');
  for (const [key, , re] of AI) if (re.test(v)) return key;
  return null;
}

/** A source as it is stored: AI assistants under one name. */
export const sourceKey = (value) => aiKey(value) ?? value;

export function sourceFromHost(host) {
  const h = String(host || '').toLowerCase().replace(/^www\./, '');
  if (!h) return '';
  const ai = aiKey(h);
  if (ai) return ai;
  for (const [re, name] of HOSTS) if (re.test(h)) return name;
  return h;
}

export function sourceFromUserAgent(ua) {
  for (const [re, name] of APPS) if (re.test(ua || '')) return name;
  return '';
}

const SEARCH = new Set(['google', 'bing', 'duckduckgo', 'yahoo', 'ecosia', 'brave', 'yandex', 'baidu']);
const SOCIAL = new Set(['youtube', 'instagram', 'tiktok', 'x', 'facebook', 'linkedin', 'discord', 'telegram', 'snapchat', 'reddit', 'twitch', 'threads', 'whatsapp', 'pinterest', 'hackernews']);
const EMAIL = new Set(['gmail', 'outlook', 'newsletter', 'email', 'mail']);
const PAID = /^(cpc|ppc|cpm|paid|paid[_-]?social|ads?|display|retargeting|sponsored)$/;

/** The family of a source, for the charts: search, ai, social, email, paid, link, referral, direct. */
export function channelOf(source, medium = '') {
  const s = String(source || '').toLowerCase();
  if (PAID.test(String(medium || '').toLowerCase())) return 'paid';
  if (!s || s === 'direct') return 'direct';
  if (aiKey(s)) return 'ai';
  if (SEARCH.has(s)) return 'search';
  if (SOCIAL.has(s)) return 'social';
  if (EMAIL.has(s) || /^e-?mail|newsletter$/.test(String(medium || ''))) return 'email';
  if (s === 'link') return 'link';
  return 'referral';
}

export function aiLabel(key) {
  return AI.find(([k]) => k === key)?.[1] ?? null;
}

const NAMES = {
  google: 'Google', youtube: 'YouTube', instagram: 'Instagram', tiktok: 'TikTok', x: 'X', facebook: 'Facebook', gmail: 'Gmail', bing: 'Bing',
  duckduckgo: 'DuckDuckGo', yahoo: 'Yahoo', ecosia: 'Ecosia', brave: 'Brave', linkedin: 'LinkedIn', discord: 'Discord', telegram: 'Telegram',
  snapchat: 'Snapchat', reddit: 'Reddit', twitch: 'Twitch', threads: 'Threads', whatsapp: 'WhatsApp', pinterest: 'Pinterest',
  hackernews: 'Hacker News', producthunt: 'Product Hunt', github: 'GitHub', outlook: 'Outlook',
};

/** Readable name of a source: "youtube" -> "YouTube", unknown sites stay as they are. */
export function sourceLabel(value) {
  if (!value) return W.source.unknown;
  const names = { ...NAMES, ...W.source };
  return aiLabel(aiKey(value)) ?? (Object.hasOwn(names, value) ? names[value] : String(value));
}
