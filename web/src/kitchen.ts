/** The stage of the first page. Each dish is a photo cut into its own pieces: they fall into the empty vessel, fire or steam finishes it, and it settles to the right. */
import { still } from "./motion";

type Place = { x: number; y: number; w: number; h: number }; // the middle, and the most it may measure, as parts of the screen
export type Dish = {
  whole: string; empty: string; pieces: string;
  under?: string; // what the photo hides: the chutney below the dosa's tip, the dosa behind the bowls. The map's green says whose it is.
  wide: Place; tall: Place;
  mouth: [x: number, y: number, half: number]; // where heat rises from, as parts of the photo
  fire: number; steam: number;
  corner?: boolean; // the photo ends at the right and below, so it stays in that corner of the screen
};
type Piece = { img: HTMLCanvasElement; over?: HTMLCanvasElement; x: number; y: number; w: number; h: number; at: number; turn: number; drift: number; weight: number };
type Bit = { x: number; y: number; at: number; size: number; colour: string; drift: number };
type Ready = { whole: HTMLImageElement; empty: HTMLImageElement; pieces: Piece[]; bits: Bit[]; landed: number; layers: boolean };

const FALL = 0.55; // seconds in the air
const clamp = (v: number, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, v));
const ease = (p: number) => (p < 0.5 ? 4 * p ** 3 : 1 - (2 - 2 * p) ** 3 / 2);
const rise = (t: number, from: number, to: number) => clamp((t - from) / (to - from));

/** The same "random" numbers every time, so a dish always builds the same way. */
export function dice(seed: number) {
  return () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };
}

/** How far above its place a piece is, and how it is turned, `t` seconds after the build began. Null before it is in sight. */
export function fall(t: number, at: number, turn: number, drop: number): { y: number; turn: number } | null {
  const p = (t - at) / FALL;
  if (p < 0) return null;
  if (p < 1) return { y: -drop * (1 - p * p), turn: turn * (1 - p) };
  const after = t - at - FALL;
  return { y: -drop * 0.02 * Math.abs(Math.sin(after * 16)) * Math.exp(-after * 11), turn: 0 };
}

/** How high the flames stand (0 to 1), `t` seconds after the last piece landed. */
export const blaze = (t: number) => ease(rise(t, -0.25, 0.35)) * (1 - ease(rise(t, 0.75, 1.9)));

function load(src: string) {
  return new Promise<HTMLImageElement>((done, fail) => { const i = new Image(); i.onload = () => done(i); i.onerror = fail; i.src = src; });
}
const sheet = (w: number, h: number) => Object.assign(document.createElement("canvas"), { width: w, height: h });

async function prepare(dish: Dish, seed: number): Promise<Ready> {
  const [whole, empty, map, under] = await Promise.all([dish.whole, dish.empty, dish.pieces, ...(dish.under ? [dish.under] : [])].map(load));
  const roll = dice(seed), W = map.width, H = map.height, cell = whole.width / W; // the map is smaller than the photo
  const read = (img: HTMLImageElement) => {
    const g = sheet(W, H).getContext("2d", { willReadFrequently: true })!;
    g.drawImage(img, 0, 0, W, H);
    return g.getImageData(0, 0, W, H).data;
  };
  const ids = read(map), photo = read(whole), hidden = (i: number) => (under ? ids[i * 4 + 1] : 0);
  const box = new Map<number, [number, number, number, number, number]>(); // left, top, right, bottom, cells
  for (let i = 0; i < W * H; i++) for (const id of [ids[i * 4], hidden(i)]) {
    if (!id) continue;
    const x = i % W, y = (i / W) | 0, b = box.get(id);
    if (!b) box.set(id, [x, y, x, y, 1]);
    else { b[0] = Math.min(b[0], x); b[1] = Math.min(b[1], y); b[2] = Math.max(b[2], x); b[3] = Math.max(b[3], y); b[4]++; }
  }
  // What lies lowest goes in first. A dish of few, large parts lets each one be seen.
  const order = [...box].sort(([a, p], [b, q]) => (box.size < 10 ? a - b : q[3] - p[3] + (roll() - 0.5) * H * 0.12));
  const step = box.size < 10 ? 0.34 : 1.35 / box.size;
  const pieces: Piece[] = [], breath = () => new Promise((go) => setTimeout(go));
  for (const [n, [id, [l, t, r, b, cells]]] of order.entries()) {
    await breath(); // one piece at a time, so the dish on the screen keeps moving meanwhile
    const w = r - l + 5, h = b - t + 5; // two cells to spare on each side
    const cut = (from: HTMLImageElement, mine: (i: number) => boolean) => {
      const mask = new ImageData(w, h), small = sheet(w, h), img = sheet(w * cell, h * cell), g = img.getContext("2d")!;
      for (let y = t; y <= b; y++) for (let x = l; x <= r; x++) if (mine(y * W + x))
        for (const [dx, dy] of [[0, 0], [1, 0], [-1, 0], [0, 1], [0, -1]]) mask.data[((y - t + 2 + dy) * w + x - l + 2 + dx) * 4 + 3] = 255; // a hair wider, so no seams show
      small.getContext("2d")!.putImageData(mask, 0, 0);
      g.drawImage(small, 0, 0, w * cell, h * cell);
      g.globalCompositeOperation = "source-in";
      g.drawImage(from, -(l - 2) * cell, -(t - 2) * cell);
      return img;
    };
    const seen = (i: number) => ids[i * 4] === id, x = (l - 2) * cell, y = (t - 2) * cell;
    const img = cut(whole, seen);
    let over: HTMLCanvasElement | undefined;
    if (under) { // the whole piece, and the part of it that lies on top of another
      const g = img.getContext("2d")!;
      g.globalCompositeOperation = "source-over";
      await breath();
      g.drawImage(cut(under, (i) => hidden(i) === id), 0, 0);
      await breath();
      over = cut(whole, (i) => seen(i) && hidden(i) > 0 && hidden(i) !== id);
    }
    pieces.push({ img, over, x, y, w: w * cell, h: h * cell, at: n * step, turn: (roll() - 0.5) * 5, drift: (roll() - 0.5) * 0.3, weight: Math.sqrt(cells / (W * H)) });
  }
  const landed = pieces[pieces.length - 1].at + FALL, bits: Bit[] = [];
  while (bits.length < 170) {
    const i = (roll() * W * H) | 0;
    if (!ids[i * 4]) continue;
    bits.push({ x: (i % W) * cell, y: ((i / W) | 0) * cell, at: roll() * landed, size: 2 + roll() * 4, drift: (roll() - 0.5) * 0.5,
      colour: `rgb(${photo[i * 4]} ${photo[i * 4 + 1]} ${photo[i * 4 + 2]})` });
  }
  return { whole, empty, pieces, bits, landed, layers: !!under };
}

const HEAT = `precision highp float; uniform vec2 r; uniform vec3 m; uniform float t,f,s,l;
float h(vec2 p){vec3 q=fract(vec3(mod(p,97.).xyx)*.1031);q+=dot(q,q.yzx+33.33);return fract((q.x+q.y)*q.z);} // small numbers: with large ones, rounding cut hard edges into the steam
float n(vec2 p){vec2 i=floor(p),u=fract(p);u=u*u*(3.-2.*u);return mix(mix(h(i),h(i+vec2(1,0)),u.x),mix(h(i+vec2(0,1)),h(i+vec2(1,1)),u.x),u.y);}
float b(vec2 p){float v=0.,a=.5;for(int i=0;i<5;i++){v+=a*n(p);p=mat2(1.6,1.2,-1.2,1.6)*p+vec2(17.,9.2);a*=.5;}return v;}
void main(){
  vec2 p=(gl_FragCoord.xy-m.xy)/m.z; vec4 c=vec4(0);
  if(f>.004){
    vec2 q=vec2(p.x*2.1,p.y*1.05-t*2.3); float w=b(q+vec2(b(q*1.5+t*.5)*1.2,b(q*1.2-t*.3)*.6));
    float reach=.3+2.1*f, y=max(p.y,0.)/reach, side=abs(p.x+(w-.5)*.5)*(.86+.75*y);
    float k=max(0.,1.-side*side)*(1.2-y)+(w-.5)*2.-.36;
    k=clamp(k*1.25,0.,1.)*smoothstep(-.42,.22,p.y+(w-.5)*.7+side*.1)*smoothstep(1.35,.95,y)*smoothstep(1.7,1.05,abs(p.x))*smoothstep(0.,.14,f);
    c=vec4(vec3(1.3*k,.92*pow(k,2.),.5*pow(k,4.6)),k*k*.7); c=mix(c,vec4(k,k*(.3+.56*k*k),k*(.04+.5*pow(k,6.)),k)*smoothstep(0.,.45,k),l); // light cannot be added to a light page, so there it covers
  }
  if(s>.004&&p.y>-.35){
    float y=p.y; vec2 q=vec2(p.x*1.5+sin(y*2.4+t*.45)*.22,y*.85-t*.34); float w=b(q+b(q*1.7-t*.12)*1.25);
    float a=smoothstep(.43,.86,w)*exp(-p.x*p.x*1.7)*smoothstep(-.3,.25,y)*(1.-smoothstep(.7,2.3,y))*s; c+=mix(vec4(vec3(1.,.95,.88)*a,a),vec4(.56,.48,.41,1.)*a*.42,l)*(1.-c.a);
  }
  gl_FragColor=min(c,1.);
}`;

/** Fire and steam, worked out for each point by the graphics chip. Without one, the dishes still build. */
function heat(canvas: HTMLCanvasElement) {
  const g = canvas.getContext("webgl", { premultipliedAlpha: true, antialias: false, powerPreference: "low-power" });
  if (!g) return null;
  const program = g.createProgram()!;
  for (const [kind, code] of [[g.VERTEX_SHADER, "attribute vec2 a;void main(){gl_Position=vec4(a,0,1);}"], [g.FRAGMENT_SHADER, HEAT]] as const) {
    const s = g.createShader(kind)!;
    g.shaderSource(s, code); g.compileShader(s); g.attachShader(program, s);
  }
  g.linkProgram(program);
  if (!g.getProgramParameter(program, g.LINK_STATUS)) return null;
  g.useProgram(program);
  g.bindBuffer(g.ARRAY_BUFFER, g.createBuffer());
  g.bufferData(g.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), g.STATIC_DRAW);
  const corner = g.getAttribLocation(program, "a");
  g.enableVertexAttribArray(corner);
  g.vertexAttribPointer(corner, 2, g.FLOAT, false, 0, 0);
  const at = Object.fromEntries(["r", "m", "t", "f", "s", "l"].map((k) => [k, g.getUniformLocation(program, k)]));
  return {
    draw(t: number, x: number, y: number, half: number, fire: number, steam: number, light: boolean) {
      g.viewport(0, 0, canvas.width, canvas.height);
      g.uniform2f(at.r, canvas.width, canvas.height); g.uniform3f(at.m, x, canvas.height - y, half);
      g.uniform1f(at.t, t % 600); g.uniform1f(at.f, fire); g.uniform1f(at.s, steam); g.uniform1f(at.l, light ? 1 : 0);
      g.drawArrays(g.TRIANGLES, 0, 3);
    },
    clear() { g.clearColor(0, 0, 0, 0); g.clear(g.COLOR_BUFFER_BIT); },
  };
}

export type Kitchen = { build: (scene: number) => void; stoke: (amount: number) => void; close: () => void };

/** Runs the stage: draws whatever dishes the page has scrolled to, and says when one starts to build. */
export function kitchen(table: HTMLCanvasElement, air: HTMLCanvasElement, sections: HTMLElement[], dishes: Dish[], onBuild: (scene: number) => void): Kitchen | null {
  const g = table.getContext?.("2d");
  if (!g) return null;
  const calm = still(), fumes = calm ? null : heat(air);
  const ready: (Ready | undefined)[] = [], asked = new Set<number>(), began: (number | undefined)[] = [];
  let W = 0, H = 0, sharp = Math.min(devicePixelRatio || 1, 2), frame = 0, tops: number[] = [], stoked = 0, closed = false;
  let px = 0, py = 0, sx = 0, sy = 0, last = 0, slow = 0;

  const measure = () => {
    W = innerWidth; H = innerHeight;
    table.width = W * sharp; table.height = H * sharp;
    const soft = Math.min(0.5, 760 / Math.max(W, H)); // flames are soft: a small picture, stretched, looks the same
    air.width = W * soft; air.height = H * soft;
    tops = sections.map((s) => s.offsetTop);
    if (calm) draw(0);
  };
  const want = (k: number) => {
    if (!dishes[k] || asked.has(k)) return;
    asked.add(k);
    prepare(dishes[k], 11 + k * 7).then((r) => { ready[k] = r; if (calm) draw(0); }, () => { asked.delete(k); });
  };
  const start = (k: number) => { began[k] = undefined; if (ready[k]) { began[k] = performance.now() / 1000 + 0.55; onBuild(k); } };

  function draw(ms: number) {
    const now = ms / 1000, y0 = scrollY, tall = W <= 820 || W / H < 0.95, light = document.documentElement.dataset.theme === "light";
    g!.setTransform(sharp, 0, 0, sharp, 0, 0);
    g!.clearRect(0, 0, W, H);
    sx += (px - sx) * 0.06; sy += (py - sy) * 0.06;
    let hot = false;
    dishes.forEach((dish, k) => {
      const away = (tops[k] - y0) / H;
      if (Math.abs(away) >= 1) { began[k] = undefined; return; } // out of sight: it builds again next time
      want(k); want(k + 1);
      const r = ready[k];
      if (!r) return;
      if (!calm && began[k] === undefined && Math.abs(away) < 0.35) start(k);
      const t = calm ? 99 : began[k] === undefined ? -1 : now - began[k]!, since = t - r.landed;
      const go = ease(rise(since, -0.1, 1.1)), place = tall ? dish.tall : dish.wide;
      const size = Math.min((place.w * W) / r.whole.width, (place.h * H) / r.whole.height) * (0.86 + 0.14 * go) * (1 - 0.14 * Math.abs(away));
      const live = calm ? 0 : 1, wide = r.whole.width * size, high = r.whole.height * size;
      let shake = 0;
      if (t > 0 && since < 0.6) for (const p of r.pieces) { const a = t - p.at - FALL; if (a > 0 && a < 0.5) shake += p.weight * Math.sin(a * 34) * Math.exp(-a * 9); }
      const x = dish.corner ? W - wide + 14 - live * sx * 16 : (tall ? place.x : place.x - 0.07 * (1 - go)) * W - wide / 2 - live * sx * 16;
      const y = (dish.corner ? H - high + 14 : place.y * H - high / 2) + away * H * 0.92 + live * (Math.sin(now * 0.8 + k) * 3 * go - sy * 10 + shake * 46);
      g!.save();
      g!.translate(x + wide / 2, y + high / 2); g!.rotate(away * 0.1); g!.translate(-wide / 2, -high / 2); g!.scale(size, size);
      const done = rise(since, 0.1, 0.35);
      if (done < 1) {
        g!.drawImage(r.empty, 0, 0, r.whole.width, r.whole.height);
        const drop = (H * 1.05) / size, air: Piece[] = [];
        const put = (p: Piece, img = p.img) => {
          const f = fall(t, p.at, p.turn, drop);
          if (!f) return;
          if (t >= p.at + FALL) { g!.drawImage(img, p.x, p.y + f.y); return; }
          g!.save();
          g!.translate(p.x + p.w / 2 + f.y * p.drift, p.y + p.h / 2 + f.y); g!.rotate(f.turn);
          g!.drawImage(img, -p.w / 2, -p.h / 2); g!.restore();
        };
        if (r.layers) { // whole things: the last one slides in behind the others, and its tip comes to lie on them
          for (let i = r.pieces.length; i--;) put(r.pieces[i]);
          for (const p of r.pieces) if (p.over) put(p, p.over);
        } else {
          for (const p of r.pieces) if (t < p.at + FALL) air.push(p); else put(p);
          for (const p of air) put(p); // what is still falling is in front of what lies in the bowl
        }
        for (const b of r.bits) {
          const f = fall(t, b.at, 0, drop);
          if (!f || t > b.at + FALL) continue;
          g!.fillStyle = b.colour; g!.beginPath();
          g!.ellipse(b.x + f.y * b.drift, b.y + f.y, b.size / size * 0.8, b.size / size * 2, b.drift, 0, 7); g!.fill();
        }
      }
      if (done > 0) { g!.globalAlpha = done; g!.drawImage(r.whole, 0, 0); g!.globalAlpha = 1; }
      g!.restore();
      if (!fumes || Math.abs(away) > 0.5 || hot) return;
      hot = true;
      stoked *= 0.982;
      const near = 1 - Math.abs(away) * 2, mx = x + dish.mouth[0] * wide, my = y + dish.mouth[1] * high, half = dish.mouth[2] * wide;
      const fire = clamp(blaze(since) * dish.fire + stoked) * near;
      sparks(now, mx, my, half, near * dish.fire * rise(since, 0, 1) * (0.55 + stoked));
      const k2 = air.width / W;
      fumes.draw(now, mx * k2, my * k2, half * k2, fire, rise(since, -0.2, 1.4) * dish.steam * near, light);
    });
    if (!hot) fumes?.clear();
  }

  const glow = Array.from({ length: 26 }, ((roll) => () => [roll(), roll(), roll()])(dice(5)));
  function sparks(now: number, x: number, y: number, half: number, strength: number) {
    if (strength < 0.02) return;
    g!.globalCompositeOperation = "lighter";
    for (const [a, b, c] of glow) {
      const p = (now * (0.16 + 0.2 * b) + a) % 1;
      g!.fillStyle = `rgb(255 ${130 + 70 * c} 60 / ${strength * Math.sin(p * Math.PI) * 0.9})`;
      g!.beginPath(); g!.arc(x + (b * 2 - 1) * half * (0.9 + p * 0.5) + Math.sin(now * 1.7 + a * 40) * 12, y - p * half * (1.1 + c), 0.8 + 1.7 * c, 0, 7); g!.fill();
    }
    g!.globalCompositeOperation = "source-over";
  }

  function loop(ms: number) {
    frame = requestAnimationFrame(loop);
    if (last && ms - last < 200) slow += ms - last > 26 ? 1 : -0.5;
    slow = Math.max(0, slow); last = ms;
    if (slow > 45 && sharp > 1) { sharp = 1; slow = 0; measure(); } // a weak graphics chip: fewer points, same motion
    draw(ms);
  }
  const point = (e: PointerEvent) => { if (e.pointerType === "mouse") { px = e.clientX / W - 0.5; py = e.clientY / H - 0.5; } };
  const watch = new ResizeObserver(measure);
  watch.observe(document.documentElement); sections.forEach((s) => watch.observe(s));
  const redraw = () => draw(0);
  if (calm) addEventListener("scroll", redraw, { passive: true });
  else { addEventListener("pointermove", point, { passive: true }); frame = requestAnimationFrame(loop); }
  return {
    build: (k) => { if (!calm) start(k); },
    stoke: (amount) => { stoked = amount; },
    close() {
      if (closed) return;
      closed = true;
      cancelAnimationFrame(frame); watch.disconnect();
      removeEventListener("scroll", redraw); removeEventListener("pointermove", point);
    },
  };
}
