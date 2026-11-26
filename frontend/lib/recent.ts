// Recent conversations, remembered in this browser only (the server keeps the messages;
// this is just the list of IDs, so "New conversation" doesn't lose the old one).

export type RecentConversation = { id: string; title: string; at: string };

const KEY = "casecounsel.recent";
const MAX = 10;

export function loadRecent(): RecentConversation[] {
  try {
    const parsed = JSON.parse(localStorage.getItem(KEY) ?? "[]");
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return []; // storage blocked or corrupt: no list, nothing breaks
  }
}

function save(list: RecentConversation[]) {
  try {
    localStorage.setItem(KEY, JSON.stringify(list.slice(0, MAX)));
  } catch {
    /* not essential */
  }
}

// Move a conversation to the top. Its title stays the first question asked in it.
export function rememberConversation(id: string, firstQuestion: string) {
  const list = loadRecent();
  const existing = list.find((c) => c.id === id);
  const title = existing?.title ?? firstQuestion.slice(0, 120);
  save([{ id, title, at: new Date().toISOString() }, ...list.filter((c) => c.id !== id)]);
}

export function forgetConversation(id: string) {
  save(loadRecent().filter((c) => c.id !== id));
}

export function clearRecent() {
  save([]);
}
