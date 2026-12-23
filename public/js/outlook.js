// An Outlook message file (.msg): the e-mail the way Outlook itself saves one that was not sent yet, so a double click opens it with its Send button.
// Inside it are folders and small files [MS-CFB]: a table of the short properties, and a file for each long one [MS-OXMSG]. The HTML goes in the RTF
// body with a mark on each tag [MS-OXRTFEX], packed [MS-OXRTFCP]: Outlook saves and reads its own e-mails this way.
import { LOGO_ID, mailParts } from './mail.js';

const plain = (t) => Uint8Array.from(t, (c) => c.charCodeAt(0) & 255); // one byte for each character
const wide = (t) => Uint8Array.from({ length: t.length * 2 }, (_, i) => (t.charCodeAt(i >> 1) >> (8 * (i & 1))) & 255); // two bytes: any language
function join(L) { const out = new Uint8Array(L.reduce((n, b) => n + b.length, 0)); let at = 0; for (const b of L) { out.set(b, at); at += b.length; } return out; }
const four = (...N) => { const b = new Uint8Array(N.length * 4), d = new DataView(b.buffer); N.forEach((n, i) => d.setUint32(i * 4, n, true)); return b; };
const timeOf = (ms) => { const t = (ms + 11644473600000) * 10000; return [t % 2 ** 32, Math.floor(t / 2 ** 32)]; }; // since the year 1601, as Windows counts

// ---------- the body ----------
// the number Outlook writes for each tag, when it opens and when it closes
const TAGS = { html: [19, 27], head: [34, 41], meta: [161], body: [50, 58], div: [96, 104], p: [64, 72], table: [96, 104], tr: [64, 72], td: [148, 156], span: [148, 156], b: [84, 92], a: [84, 92], br: [116], img: [84] };
const CHARS = { nbsp: "\\'a0", amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" };
const safe = (t) => t.replace(/[\r\n\t]+/g, ' ').replace(/[\\{}]/g, '\\$&').replace(/[^\x20-\x7e]/g, (c) => `\\u${(c.charCodeAt(0) << 16) >> 16}?`);
const only = (rtf) => `\\htmlrtf ${rtf}\\htmlrtf0 `; // for a program that reads the RTF and not the HTML in it
export function rtfOf(html) {
  const out = ['{\\rtf1\\ansi\\ansicpg1252\\fromhtml1 \\deff0{\\fonttbl', '{\\f0\\fswiss Arial;}', '{\\f1\\fmodern Courier New;}', '{\\f2\\fnil\\fcharset2 Symbol;}', '{\\f3\\fmodern\\fcharset0 Courier New;}}', '{\\colortbl\\red0\\green0\\blue0;}', '\\uc1\\pard\\plain\\deftab360 \\f0\\fs24 '];
  for (const [t] of html.matchAll(/<[^>]*>|&[#\w]+;|&|[^<&]+/g)) {
    const [, end, tag] = /^<(\/?)(\w+)/.exec(t) || [], char = CHARS[/^&([#\w]+);$/.exec(t)?.[1]];
    if (tag) out.push(`{\\*\\htmltag${TAGS[tag.toLowerCase()]?.[end ? 1 : 0] ?? 84} ${safe(t)}}${/^<(\/p|\/tr|br)\b/i.test(t) ? only('\\par') : /^<\/td/i.test(t) ? only('\\tab') : ''}`);
    else if (char) out.push(`{\\*\\htmltag84 ${t}}${only(char)}`);
    else if (t.trim() || !t.includes('\n')) out[out.length - 1] += safe(t); // on the same line: a line break in RTF is nothing, a space is a space
  }
  return out.join('\r\n') + '}';
}
const CRC = Uint32Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? (c >>> 1) ^ 0xEDB88320 : c >>> 1; return c >>> 0; });
export function pack(rtf) {
  const raw = plain(rtf), end = (207 + raw.length) % 4096, out = []; // 207: the text every reader starts with
  for (let i = 0; i <= raw.length; i += 8) {
    const part = raw.subarray(i, i + 8), last = part.length < 8; // eight characters after a byte that says they are as they are; the end is a mark that points at itself
    out.push(last ? 1 << part.length : 0, ...part); if (last) out.push(end >> 4, (end & 15) << 4);
  }
  let crc = 0; for (const b of out) crc = CRC[(crc ^ b) & 255] ^ (crc >>> 8);
  return join([four(out.length + 12, raw.length, 0x75465A4C, crc), Uint8Array.from(out)]);
}

// ---------- the container ----------
// Everything is in blocks of 512 bytes, and a table says which block comes after which; what is under 4096 bytes is kept together, in blocks of 64
const END = 0xFFFFFFFE, NONE = 0xFFFFFFFF, TABLE = 0xFFFFFFFD;
const full = (b, size, by = 0) => { const out = new Uint8Array(Math.ceil(b.length / size) * size).fill(by); out.set(b); return out; };
function chain(next, length, size) { const at = next.length, n = Math.ceil(length / size); for (let i = 1; i <= n; i++) next.push(i < n ? at + i : END); return n ? at : END; }
export function compound(files, id) { // files = [['folder/name', bytes]], one folder deep; id = what kind of file it is
  const root = { kind: 5, name: 'Root Entry', id, kids: [] }, all = [root], next = [], body = [], small = [], nextSmall = [];
  const add = (dad, x) => { dad.kids.push(x); all.push(x); return x; }, put = (b) => { body.push(full(b, 512)); return chain(next, b.length, 512); };
  for (const [path, data] of files) { const [name, folder] = path.split('/').reverse(); add(folder ? root.kids.find((k) => k.name === folder) || add(root, { kind: 1, name: folder, kids: [] }) : root, { kind: 2, name, data }); }
  // the names of a folder are a balanced tree, the short ones first: Windows finds a name by going left or right
  const tree = (L, depth, last) => { if (!L.length) return NONE; const i = L.length >> 1, x = L[i]; x.left = tree(L.slice(0, i), depth + 1, last); x.right = tree(L.slice(i + 1), depth + 1, last); x.black = !depth || depth < last; return all.indexOf(x); };
  for (const d of all) if (d.kids) d.first = tree(d.kids.sort((a, b) => a.name.length - b.name.length || (a.name.toUpperCase() < b.name.toUpperCase() ? -1 : 1)), 0, Math.floor(Math.log2(d.kids.length || 1)));
  for (const f of all) if (f.data) { f.size = f.data.length; f.start = f.size >= 4096 ? put(f.data) : chain(nextSmall, f.size, 64); if (f.size && f.size < 4096) small.push(full(f.data, 64)); }
  const together = join(small); root.size = together.length; root.start = put(together);
  const small0 = put(full(four(...nextSmall), 512, 255)), list0 = put(full(join(all.map((x) => {
    const e = new Uint8Array(128), d = new DataView(e.buffer); e.set(wide(x.name)); d.setUint16(64, x.name.length * 2 + 2, true); e[66] = x.kind; e[67] = x === root || x.black ? 1 : 0;
    e.set(four(x.left ?? NONE, x.right ?? NONE, x.first ?? NONE), 68); if (x.id) e.set(x.id, 80); e.set(four(x.start || 0, x.size || 0), 116); return e;
  })), 512).map((v, i) => (i >= all.length * 128 && i % 128 >= 68 && i % 128 < 80 ? 255 : v))); // an entry that is not used points at nothing
  let n = 0; while (n * 128 < next.length + n) n++; if (n > 109) throw new Error('This e-mail is too big');
  const table0 = next.length, table = Array.from({ length: n }, (_, i) => table0 + i); next.push(...table.map(() => TABLE));
  const head = new Uint8Array(512).fill(255); head.set([0xD0, 0xCF, 0x11, 0xE0, 0xA1, 0xB1, 0x1A, 0xE1]); head.fill(0, 8, 76); head.set([0x3E, 0, 3, 0, 0xFE, 0xFF, 9, 0, 6], 24);
  head.set(four(n, list0, 0, 4096, small0, Math.ceil(nextSmall.length / 128), END, 0, ...table), 44);
  return join([head, ...body, full(four(...next), 512, 255)]);
}

// ---------- the file ----------
const TEXT = 0x1F, BYTES = 0x102, TIME = 0x40, name8 = (n) => n.toString(16).toUpperCase().padStart(8, '0');
// the properties of the e-mail, of one address or of one attachment: [number and kind, value, may it be changed]
function write(add, at, head, props) {
  const rows = props.map(([tag, v, flags = 6]) => {
    const kind = tag & 0xffff; if (kind === TIME) return four(tag, flags, ...timeOf(v)); if (kind !== TEXT && kind !== BYTES) return four(tag, flags, v, 0);
    const b = kind === TEXT ? wide(v) : v; add(`${at}__substg1.0_${name8(tag)}`, b); return four(tag, flags, b.length + (kind === TEXT ? 2 : 0), 0);
  });
  add(`${at}__properties_version1.0`, join([head, ...rows]));
}
const UNICODE = 0x00040E79, ONE_OFF = '\0\0\0\0\x81\x2b\x1f\xa4\xbe\xa3\x10\x19\x9d\x6e\x00\xdd\x01\x0f\x54\x02\0\0\x01\x80'; // an address written in full, in no address book
const MESSAGE = Uint8Array.of(0x0B, 0x0D, 2, 0, 0, 0, 0, 0, 0xC0, 0, 0, 0, 0, 0, 0, 0x46);
// the same things as mailFile in mail.js. due = "Do not deliver before", in Options, Delay Delivery
export function msgFile(m, set, me = {}, { due, now = Date.now() } = {}) {
  const { subject, to, cc, html, text, pic } = mailParts(m, set, me), who = [...to.map((x) => [x, 1]), ...cc.map((x) => [x, 2])], shown = (L) => L.map((x) => x.name || x.mail).join('; ');
  const files = [], add = (name, data) => files.push([name, data]);
  for (const n of ['00020102', '00030102', '00040102']) add(`__nameid_version1.0/__substg1.0_${n}`, new Uint8Array(0)); // no properties with names of their own
  const pics = pic ? 1 : 0, key = (seed) => Uint8Array.from({ length: 16 }, (_, i) => (Math.random() * 256) ^ (seed.charCodeAt(i % seed.length) & 255));
  write(add, '', four(0, 0, who.length, pics, who.length, pics, 0, 0), [
    [0x001A001F, 'IPM.Note'], [0x0037001F, subject], [0x003D001F, ''], [0x0E1D001F, subject, 2], [0x0070001F, subject], [0x0E04001F, shown(to), 2], [0x0E03001F, shown(cc), 2], [0x0E02001F, '', 2],
    [0x0E070003, 8 | (pic ? 16 : 0)], // 8: it was not sent yet. With no sender in it, it goes from the person's own account
    [0x1000001F, text.replace(/\n/g, '\r\n')], [0x10090102, pack(rtfOf(html))], [0x0E1F000B, 1], [0x59090003, 2], [0x3FDE0003, 65001], [0x0E01000B, 0],
    [0x0002000B, 1], [0x00170003, 1], [0x0023000B, 0], [0x00260003, 0], [0x0029000B, 0], [0x00360003, 0], [0x10800003, 0xFFFFFFFF], [0x0FFE0003, 5, 2], [0x0FF40003, 2, 2], [0x0FF70003, 0, 2], [0x340D0003, UNICODE, 2], [0x0E1B000B, pics, 2],
    ...(due ? [[0x000F0040, due], [0x3FEF0040, due]] : []), // the time the sender asked for, and the time Outlook lets it go: always the same one [MS-OXOMSG]
    [0x30070040, now, 2], [0x30080040, now, 2], [0x300B0102, key(subject || 'x')]]);
  who.forEach(([{ name, mail }, kind], i) => { // 0E0F: 0, nobody has taken it to deliver yet. In an e-mail that was sent it is 1, and a mail program may then pass this person by
    const show = name || mail, id = join([plain(ONE_OFF), wide(`${show}\0SMTP\0${mail}\0`)]);
    write(add, `__recip_version1.0_#${name8(i)}/`, four(0, 0), [[0x30000003, i], [0x0FF60102, four(i)], [0x0C150003, kind], [0x0E0F000B, 0], [0x0FFE0003, 6], [0x39000003, 0], [0x0FFF0102, id], [0x0FF90102, id], [0x5FF70102, id], [0x300B0102, plain(`SMTP:${mail.toUpperCase()}\0`)],
      [0x3001001F, show], [0x3002001F, 'SMTP'], [0x3003001F, mail], [0x39FE001F, mail], [0x3A20001F, show], [0x5FF6001F, show], [0x3A40000B, 0], [0x5FFD0003, 1], [0x5FFF0003, 0]]);
  });
  if (pic) {
    write(add, '__attach_version1.0_#00000000/', four(0, 0), [[0x0E210003, 0, 2], [0x0FFE0003, 7, 2], [0x0FF40003, 2, 2], [0x0FF70003, 0, 2], [0x37050003, 1, 7], [0x370B0003, 0xFFFFFFFF, 7], [0x340D0003, UNICODE, 2], [0x0FF90102, four(0), 2], [0x30070040, now], [0x30080040, now],
      [0x37010102, plain(atob(pic.b64))], [0x37020102, new Uint8Array(0)], [0x3001001F, pic.name], [0x3703001F, pic.name.replace(/^.*(?=\.)/, '')], [0x3704001F, pic.name], [0x3707001F, pic.name], [0x370E001F, pic.type], [0x3712001F, LOGO_ID],
      [0x37140003, 4], [0x7FFA0003, 0], [0x7FFD0003, 0], [0x7FFE000B, 1], [0x7FFF000B, 0]]); // 4 and hidden: a picture inside the text, not a file under the subject
  }
  return compound(files, MESSAGE);
}
