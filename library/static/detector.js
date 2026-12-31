// Decides when to take a photo. Fed small greyscale frames (W x H bytes); knows nothing about the camera.
// It waits until something new lies still on the table, so hands moving a book never trigger it.
export const W = 64, H = 48, N = W * H;

const ring = [];
for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) if (x < 3 || y < 3 || x >= W - 3 || y >= H - 3) ring.push(y * W + x);

function median(a) { return a.sort((p, q) => p - q)[a.length >> 1]; }

// Share of cells that differ, ignoring the overall brightness shift of a camera's automatic exposure
function changed(a, b, limit) {
  const shift = Math.max(-25, Math.min(25, median(ring.map(i => a[i] - b[i]))));
  let n = 0;
  for (let i = 0; i < N; i++) if (Math.abs(a[i] - b[i] - shift) > limit) n++;
  return n / N;
}

// Same picture, perhaps nudged a little? Tries small shifts and returns the smallest difference.
function difference(a, b) {
  let best = 1;
  for (let dy = -6; dy <= 6; dy += 1) for (let dx = -8; dx <= 8; dx += 1) {
    let n = 0, c = 0;
    for (let y = 6; y < H - 6; y += 2) for (let x = 8; x < W - 8; x += 2) {
      c++;
      if (Math.abs(a[(y + dy) * W + x + dx] - b[y * W + x]) > 22) n++;
    }
    if (n / c < best) best = n / c;
  }
  return best;
}

export class Detector {
  constructor(sides = ['front', 'back'], stillMs = 800) {
    this.sides = sides; this.stillMs = stillMs; this.table = null; this.reset();
  }
  reset() { this.step = 0; this.last = null; this.away = true; this.stir = 0; this.movedAt = null; this.prev = null; }
  clearTable() { this.table = null; this.reset(); }

  // The photo for the present step was taken (automatically or by hand).
  taken(frame) {
    this.last = Uint8Array.from(frame); this.away = false; this.stir = 0;
    this.step = (this.step + 1) % this.sides.length;
  }

  // Returns {take: side or null, hint}
  feed(frame, t) {
    const motion = this.prev ? changed(frame, this.prev, 14) : 1;
    this.prev = Uint8Array.from(frame);
    if (motion > .015 || this.movedAt === null) this.movedAt = t;
    this.stir = Math.max(this.stir, this.last && motion < 1 ? motion : 0);
    const still = t - this.movedAt;
    if (!this.table) {
      if (still < this.stillMs) return { take: null, hint: 'learning' };
      this.table = Uint8Array.from(frame);
    }
    const present = changed(frame, this.table, 24) > .1;
    if (!present) {
      if (still >= this.stillMs) {
        this.away = true;
        for (let i = 0; i < N; i++) this.table[i] += Math.round((frame[i] - this.table[i]) * .2);   // follow daylight
      }
      return { take: null, hint: this.step ? 'turn' : 'place' };
    }
    if (still < this.stillMs) return { take: null, hint: this.last && this.stir < .08 && !this.away ? (this.step ? 'turn' : 'next') : 'hold' };
    if (this.last && !this.away) {
      // Something is lying still, and the table was never seen empty since the last photo.
      const waiting = { take: null, hint: this.step ? 'turn' : 'next' };
      if (this.stir < .08) return waiting;
      const same = difference(frame, this.last) < .12;
      // Plain cloth bindings look alike on both sides: accept those after a longer rest, but never as a new book.
      if (same && (this.step === 0 || still < 3 * this.stillMs)) return waiting;
    }
    return { take: this.sides[this.step], hint: 'hold' };
  }

  // Where the book lies, as fractions of the picture, with a margin. Used to trim the photo.
  box(frame) {
    if (!this.table) return [0, 0, 1, 1];
    const col = new Array(W).fill(0), rowN = new Array(H).fill(0);
    for (let i = 0; i < N; i++) if (Math.abs(frame[i] - this.table[i]) > 24) { col[i % W]++; rowN[i / W | 0]++; }
    const span = (a, min) => [a.findIndex(v => v >= min), a.length - [...a].reverse().findIndex(v => v >= min)];
    const [x0, x1] = span(col, 5), [y0, y1] = span(rowN, 5);
    if (x0 < 0 || y0 < 0 || x1 - x0 < 8 || y1 - y0 < 8) return [0, 0, 1, 1];
    return [Math.max(0, (x0 - 2) / W), Math.max(0, (y0 - 2) / H), Math.min(1, (x1 + 2) / W), Math.min(1, (y1 + 2) / H)];
  }
}
