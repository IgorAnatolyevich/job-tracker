// Names and dates as the page shows them.

const LABEL = {
  wishlist: "Wishlist",
  applied: "Applied",
  screening: "Screening",
  interview: "Interview",
  offer: "Offer",
  rejected: "Rejected",
  ghosted: "Ghosted",
  withdrawn: "Withdrawn",
  hr: "HR call",
  technical: "Technical",
  take_home: "Take-home",
  final: "Final",
  other: "Meeting",
  unknown: "Unknown",
};
const MEETING = {
  hr: "HR call",
  technical: "Technical interview",
  take_home: "Take-home task",
  final: "Final interview",
  other: "Meeting",
};
const SOURCE = {
  linkedin: "LinkedIn",
  greenhouse: "Greenhouse",
  workable: "Workable",
  recruitee: "Recruitee",
  other: "Company site",
  none: "No link",
};
const LOCALE = "en-GB";
const DAY_MS = 86400000;

export const label = (key) => LABEL[key] || key;
export const meetingName = (kind) => MEETING[kind] || MEETING.other;
export const sourceName = (key) => SOURCE[key] || key;
export const pct = (x) => `${Math.round(x * 100)}%`;
export const plural = (n, word, many = `${word}s`) => `${n} ${n === 1 ? word : many}`;
export const parseDay = (iso) => new Date(`${iso}T00:00:00`);

export const fmtDay = (iso) =>
  parseDay(iso).toLocaleDateString(LOCALE, { day: "numeric", month: "short" });
export const fmtLongDay = (iso) =>
  parseDay(iso).toLocaleDateString(LOCALE, {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
  });
export const fmtTime = (date) =>
  date.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });
export const fmtDateTime = (iso) =>
  new Date(iso).toLocaleString(LOCALE, {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });

// "today 15:00", "tomorrow 10:00", or the full date for anything further away.
export function whenLabel(iso, today) {
  const days = Math.round((parseDay(iso.slice(0, 10)) - parseDay(today)) / DAY_MS);
  const time = fmtTime(new Date(iso));
  if (days === 0) return `today ${time}`;
  if (days === 1) return `tomorrow ${time}`;
  if (days === -1) return `yesterday ${time}`;
  return fmtDateTime(iso);
}

// Only web links become clickable: a stored "javascript:" URL must never run.
export function safeUrl(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : null;
  } catch {
    return null;
  }
}
