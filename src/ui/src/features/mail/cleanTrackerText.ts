// -------------------------------------------------------------------------------------
// URL Sanitizer & Tracking Cleaner for Human-Readable Email Bodies
// -------------------------------------------------------------------------------------
export function cleanTrackerText(text: string): { cleanText: string; actionLinks: { label: string; url: string }[] } {
  if (!text) return { cleanText: '', actionLinks: [] };

  const actionLinks: { label: string; url: string }[] = [];
  let s = text;

  // Extract explicit markdown links: [Label](url)
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_m, label, url) => {
    const l = String(label || '').trim();
    if (url.length > 50 || url.includes('webengage') || url.includes('click') || url.includes('track')) {
      actionLinks.push({ label: l, url });
      return `【${l}】`;
    }
    actionLinks.push({ label: l, url });
    return `【${l}】`;
  });

  // Extract inline URLs with labels like "Verify email / mobile (https://...)"
  s = s.replace(/([A-Za-z0-9\s/\-_]{3,40})\s*\((https?:\/\/[^\s)]+)\)/g, (_m, label, url) => {
    const l = String(label || '').trim();
    actionLinks.push({ label: l, url });
    return `【${l}】`;
  });

  // Remove standalone tracking pixel image URLs (e.g. https://.../g1.jpg?p-eyJ...)
  s = s.replace(/https?:\/\/[^\s)]+(?:\.jpg|\.png|\.gif|\/pixel|\/open|\/beacon)[^\s)]*/gi, '');

  // Replace remaining long URLs (>= 50 chars) with a clean link reference
  s = s.replace(/https?:\/\/([^/\s]+)[^\s]*/g, (match, domain) => {
    if (match.length > 50) {
      actionLinks.push({ label: `Open on ${domain}`, url: match });
      return `[Link: ${domain}]`;
    }
    return match;
  });

  // Remove artifacts like "Image" on isolated lines
  s = s.replace(/^\s*Image\s*$/gim, '');
  // Clean excessive blank lines
  s = s.replace(/\n{3,}/g, '\n\n').trim();

  return { cleanText: s, actionLinks };
}
