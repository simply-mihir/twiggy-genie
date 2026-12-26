import { useEffect, useRef, useState } from "react";
import eyes from "./genie/eyes.webp";
import body from "./genie/genie.webp";
import lamp from "./genie/lamp.webp";
import { still } from "./motion";

// Where things are, as parts of the 4 by 5 picture, measured when it was rendered.
const FACE = [0.41042, 0.16333, 0.18646, 0.0775], LAMP = [0.20833, 0.8, 0.62604, 0.1875], SPOUT = [0.2135, 0.848];

/** The body is a sheet pinned to the spout: the higher up, the freer it moves. `out` 0 is inside the lamp, 1 is all the way out, head first. */
const SHEET = `
attribute vec2 at; uniform float time, out_, lean; uniform vec2 spout; varying vec2 uv; varying float seen;
void main() {
  uv = at; float up = clamp((spout.y - at.y) / spout.y, 0., 1.), free = pow(up, 1.3);
  float e = clamp(out_ * 1.7 - .7 * (1. - up), 0., 1.); e = e * e * (3. - 2. * e);
  vec2 p = at - spout;
  p.x += .013 * free * sin(time * 1.15 - up * 2.4) + .007 * sin(time * 1.9 + at.y * 17.) * smoothstep(0., .14, up) * smoothstep(.55, .25, up) - lean * .030 * free;
  p.y += .010 * free * sin(time * 1.5) + lean * .010 * free;
  p *= vec2(e * e, e); p.x += sin(e * 7. + up * 5.) * (1. - e) * e * .30;
  seen = smoothstep(.0, .22, e); p += spout;
  gl_Position = vec4(p.x * 2. - 1., 1. - p.y * 2., 0., 1.);
}`;
const SKIN = `
precision mediump float; uniform sampler2D body, eyes; uniform vec4 face; uniform float shut, look; varying vec2 uv; varying float seen;
void main() {
  vec4 c = texture2D(body, uv); vec2 f = (uv - face.xy) / face.zw;
  if (f.x > 0. && f.x < 1. && f.y > 0. && f.y < 1.) { c = mix(c, texture2D(eyes, vec2(.5 + f.x * .5, f.y)), look); c = mix(c, texture2D(eyes, vec2(f.x * .5, f.y)), shut); }
  gl_FragColor = c * seen;
}`;
const FLAT = `
attribute vec2 at; uniform vec4 box; uniform float tilt; varying vec2 uv;
void main() { uv = at; vec2 p = box.xy + at * box.zw, c = box.xy + box.zw * vec2(.45, 1.); vec2 d = (p - c) * vec2(.8, 1.);
  d = vec2(d.x * cos(tilt) - d.y * sin(tilt), d.x * sin(tilt) + d.y * cos(tilt)); p = c + d / vec2(.8, 1.); gl_Position = vec4(p.x * 2. - 1., 1. - p.y * 2., 0., 1.); }`;
const PLAIN = `precision mediump float; uniform sampler2D body; varying vec2 uv; void main() { gl_FragColor = texture2D(body, uv); }`;
/** Smoke and a few sparks that keep leaving the spout. Each has its own age, so nothing has to be remembered between frames. */
const PUFF = `
attribute vec2 at; uniform float time, out_, size; uniform vec2 spout; varying vec4 tint;
void main() {
  float spark = step(.72, fract(at.x * 7.31)), age = fract(time * mix(.11, .19, at.y) + at.x), side = fract(at.x * 13.7) - .5;
  vec2 p = spout + vec2(side * .12 + age * (.22 + .5 * fract(at.y * 5.3)) + .03 * sin(age * 7. + at.x * 40.), -age * mix(.30, .52, at.y));
  float fade = smoothstep(0., .12, age) * smoothstep(1., .35, age) * smoothstep(.1, .6, out_);
  gl_PointSize = size * mix(mix(.05, .17, age), .010, spark); tint = mix(vec4(.13, .55, .46, .08), vec4(1., .74, .36, .85), spark) * fade; tint.rgb *= tint.a;
  gl_Position = vec4(p.x * 2. - 1., 1. - p.y * 2., 0., 1.);
}`;
const SOFT = `precision mediump float; varying vec4 tint; void main() { gl_FragColor = tint * smoothstep(.5, 0., length(gl_PointCoord - .5)); }`;

const load = (src: string) => new Promise<HTMLImageElement>((done, fail) => { const i = new Image(); i.onload = () => done(i); i.onerror = fail; i.src = src; });

type Mood = { here: boolean; reading: boolean };

/** Draws until the returned function is called. Throws where there is no WebGL. */
async function summon(canvas: HTMLCanvasElement, mood: { current: Mood }, gone: () => boolean) {
  const pictures = await Promise.all([body, eyes, lamp].map(load));
  if (gone()) return () => {};
  const g = canvas.getContext("webgl", { premultipliedAlpha: true, antialias: true, powerPreference: "low-power" });
  if (!g) throw new Error("no WebGL");
  const program = (v: string, f: string) => {
    const p = g.createProgram()!;
    for (const [kind, text] of [[g.VERTEX_SHADER, v], [g.FRAGMENT_SHADER, f]] as const) { const s = g.createShader(kind)!; g.shaderSource(s, text); g.compileShader(s); g.attachShader(p, s); }
    g.bindAttribLocation(p, 0, "at"); g.linkProgram(p);
    if (!g.getProgramParameter(p, g.LINK_STATUS)) throw new Error(g.getProgramInfoLog(p) ?? "shader");
    return { use: () => g.useProgram(p), set: (name: string, ...v: number[]) => { const at = g.getUniformLocation(p, name); [g.uniform1f, g.uniform2f, , g.uniform4f][v.length - 1]!.apply(g, [at, ...v] as never); }, pick: (name: string, unit: number) => g.uniform1i(g.getUniformLocation(p, name), unit) };
  };
  const points = (list: number[]) => { const b = g.createBuffer(); g.bindBuffer(g.ARRAY_BUFFER, b); g.bufferData(g.ARRAY_BUFFER, new Float32Array(list), g.STATIC_DRAW); return { bind: () => { g.bindBuffer(g.ARRAY_BUFFER, b); g.vertexAttribPointer(0, 2, g.FLOAT, false, 0, 0); }, n: list.length / 2 }; };
  const X = 14, Y = 44, cells: number[] = [];
  for (let y = 0; y < Y; y++) for (let x = 0; x < X; x++) for (const [i, j] of [[0, 0], [1, 0], [0, 1], [0, 1], [1, 0], [1, 1]]) cells.push((x + i) / X, (y + j) / Y);
  const sheet = points(cells), square = points([0, 0, 1, 0, 0, 1, 0, 1, 1, 0, 1, 1]), puffs = points(Array.from({ length: 34 }, (_, i) => [(i * 0.61803) % 1, (i * 0.7549) % 1]).flat());
  g.enableVertexAttribArray(0); g.enable(g.BLEND); g.blendFunc(g.ONE, g.ONE_MINUS_SRC_ALPHA); g.pixelStorei(g.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
  pictures.forEach((p, unit) => {
    g.activeTexture(g.TEXTURE0 + unit); g.bindTexture(g.TEXTURE_2D, g.createTexture()); g.texImage2D(g.TEXTURE_2D, 0, g.RGBA, g.RGBA, g.UNSIGNED_BYTE, p);
    for (const [k, v] of [[g.TEXTURE_WRAP_S, g.CLAMP_TO_EDGE], [g.TEXTURE_WRAP_T, g.CLAMP_TO_EDGE], [g.TEXTURE_MIN_FILTER, g.LINEAR]]) g.texParameteri(g.TEXTURE_2D, k, v);
  });
  const skin = program(SHEET, SKIN), flat = program(FLAT, PLAIN), puff = program(PUFF, SOFT);

  let frame = 0, before = 0, time = 0, out = 0, look = 0, lean = 0, blink = 2.5;
  const fit = () => { const high = Math.min(1200, Math.round(canvas.clientHeight * Math.min(devicePixelRatio || 1, 2))) || 1; if (canvas.height !== high) { canvas.height = high; canvas.width = Math.round(high * 0.8); } };
  const near = (from: number, to: number, speed: number, dt: number) => from + (to - from) * (1 - Math.exp(-speed * dt));
  const draw = (now: number) => {
    frame = 0;
    const dt = Math.min(0.05, (now - (before || now)) / 1000), { here, reading } = mood.current;
    before = now; time += dt;
    out = here ? Math.min(1, out + dt / 1.7) : Math.max(0, out - dt / 0.5);
    look = near(look, reading ? 1 : 0, 14, dt); lean = near(lean, reading ? 1 : 0, 4, dt);
    if (time > blink + 0.16) blink = time + 2.2 + 3.4 * Math.abs(Math.sin(time * 12.9));
    const shut = time > blink ? Math.sin(((time - blink) / 0.16) * Math.PI) : 0, moving = out > 0 && out < 1;
    g.viewport(0, 0, canvas.width, canvas.height); g.clearColor(0, 0, 0, 0); g.clear(g.COLOR_BUFFER_BIT);
    flat.use(); square.bind(); flat.pick("body", 2); flat.set("box", ...LAMP); flat.set("tilt", moving ? Math.sin(time * 34) * 0.022 * Math.sin(out * Math.PI) : 0); g.drawArrays(g.TRIANGLES, 0, square.n);
    puff.use(); puffs.bind(); puff.set("time", time); puff.set("out_", out); puff.set("size", canvas.height); puff.set("spout", ...SPOUT); g.drawArrays(g.POINTS, 0, puffs.n);
    skin.use(); sheet.bind(); skin.pick("body", 0); skin.pick("eyes", 1); skin.set("face", ...FACE); skin.set("spout", ...SPOUT); skin.set("time", time); skin.set("out_", out); skin.set("lean", lean); skin.set("look", look); skin.set("shut", shut > 0.35 ? 1 : 0); g.drawArrays(g.TRIANGLES, 0, sheet.n);
    if (here || out > 0) wake(); else before = 0; // back in the lamp: nothing to draw until the next new chat
  };
  // Hidden on a screen with no room for it: then it does not draw either.
  const wake = () => { if (!frame && !gone() && getComputedStyle(canvas).visibility !== "hidden") frame = requestAnimationFrame(draw); else if (!frame) before = 0; };
  const sizes = new ResizeObserver(() => { fit(); wake(); });
  sizes.observe(canvas); canvas.addEventListener("wake", wake); fit(); wake();
  return () => { cancelAnimationFrame(frame); sizes.disconnect(); canvas.removeEventListener("wake", wake); };
}

/** The genie beside the greeting. He comes out of the lamp, looks at the message box while something is written, and goes back in when it is sent.
 * Only a picture: the greeting says everything. Without WebGL, or for someone who asked for less motion, he stands still. */
export function Genie({ here, reading }: Mood) {
  const canvas = useRef<HTMLCanvasElement>(null), mood = useRef<Mood>({ here, reading });
  const [plain, setPlain] = useState(still);
  useEffect(() => { mood.current = { here, reading }; canvas.current?.dispatchEvent(new Event("wake")); }, [here, reading]);
  useEffect(() => {
    const c = canvas.current;
    if (!c) return;
    let left = false, stop = () => {};
    const lost = () => setPlain(true);
    c.addEventListener("webglcontextlost", lost);
    summon(c, mood, () => left).then((s) => { if (left) s(); else stop = s; }).catch(lost);
    return () => { left = true; stop(); c.removeEventListener("webglcontextlost", lost); };
  }, [plain]);
  if (!plain) return <canvas className="spirit" ref={canvas} width={8} height={10} aria-hidden="true" />;
  return <svg className="spirit" viewBox="0 0 960 1200" aria-hidden="true"><image href={lamp} x="200" y="960" width="601" height="225" /><image href={body} width="960" height="1200" /></svg>;
}

/** The lamp beside "Genie is working on it". */
export const Lamp = () => <span className="lamp" aria-hidden="true"><i /><i /><img src={lamp} alt="" width={601} height={225} /></span>;
