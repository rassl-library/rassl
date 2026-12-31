// Run: node --test tests/
import test from 'node:test';
import assert from 'node:assert/strict';
import { Detector, W, H, N } from '../library/static/detector.js';
import { norm, prepare, search } from '../docs/catalogue.js';

let seed = 1; const rnd = () => (seed = seed * 16807 % 2147483647) / 2147483647;
const noise = v => Math.max(0, Math.min(255, v + (rnd() - .5) * 6));
const scene = (book, ox = 0, light = 0) => Uint8Array.from({ length: N }, (_, i) => {
  const x = i % W - 16 - ox, y = (i / W | 0) - 6;
  return noise((book && x >= 0 && x < 30 && y >= 0 && y < 36 ? book(x, y) : 150) + light);
});
const hand = () => Uint8Array.from({ length: N }, (_, i) => noise(i % W < 40 ? 60 + rnd() * 90 : 150));
const front = (x, y) => y > 8 && y < 14 && x > 4 && x < 26 ? 240 : 50, back = (x, y) => y > 24 && x > 18 ? 250 : 70, cloth = () => 60, other = (x, y) => (x + y) % 9 < 4 ? 220 : 20;

function play(steps, d = new Detector()) {
  let t = 0; const took = [];
  for (const [f, ms] of steps) for (const end = t + ms; t < end; t += 100) {
    const fr = f(), r = d.feed(fr, t);
    if (r.take) { took.push(r.take); d.taken(fr); }
  }
  return took;
}
const S = (b, ms, ox, l) => [() => scene(b, ox, l), ms], move = [hand, 600], empty = S(null, 1500);

test('front, back, next book', () => assert.deepEqual(play([empty, move, S(front, 2000), move, S(back, 2000), move, S(other, 2000), move, S(cloth, 2000)]), ['front', 'back', 'front', 'back']));
test('book lifted out of view to turn it', () => assert.deepEqual(play([empty, move, S(front, 1500), move, empty, move, S(back, 1500), move, empty]), ['front', 'back']));
test('a book left lying is photographed once', () => assert.deepEqual(play([empty, move, S(front, 9000)]), ['front']));
test('finished book left lying does not start a new record', () => assert.deepEqual(play([empty, move, S(front, 1500), move, S(back, 9000), move, S(back, 5000, 2)]), ['front', 'back']));
test('plain cloth binding, both sides alike', () => assert.deepEqual(play([empty, move, S(cloth, 1500), move, S(cloth, 3500), move, empty]), ['front', 'back']));
test('daylight change on an empty table takes nothing', () => assert.deepEqual(play([empty, S(null, 2000, 0, 15), S(null, 2000, 0, 24)]), []));
test('constant movement takes nothing', () => assert.deepEqual(play([empty, [hand, 5000]]), []));
test('the photo is trimmed to the book', () => {
  const d = new Detector(); play([empty], d);
  const [x0, y0, x1, y1] = d.box(scene(front));
  assert.ok(Math.abs(x0 * W - 14) < 2 && Math.abs(x1 * W - 48) < 3 && Math.abs(y0 * H - 4) < 2 && Math.abs(y1 * H - 44) < 3);
});

const books = prepare([{ id: '1', t: 'The Mahāvaṃsa', a: 'Wilhelm Geiger', i: '9788120602182' }, { id: '2', t: 'ගම්පෙරළිය', a: 'Martin Wickramasinghe' }, { id: '3', t: 'யாழ்ப்பாண சரித்திரம்', a: '' }]);
const ids = q => search(books, q).hits.map(b => b.id);
test('public search', () => {
  assert.deepEqual(ids('mahavamsa geiger'), ['1']);
  assert.deepEqual(ids('978-81-206-0218-2'), ['1']);
  assert.deepEqual(ids('ගම්පෙරළිය'), ['2']);
  assert.deepEqual(ids('சரித்திரம்'), ['3']);
  assert.deepEqual(ids('wickremesinghe'), ['2']);
  assert.deepEqual(ids('zzzz'), []);
  assert.equal(norm('ශ්\u200dරී'), norm('ශ්රී'));
});
