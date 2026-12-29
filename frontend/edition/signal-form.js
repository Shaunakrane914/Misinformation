// A deformable closed sweep. Each row is one cross-section of the same
// object. Both the triangulated skin and the free particles sample this grid.
export const segments = 320,
  sides = 96;
const turn = Math.PI * 2;
const { sin, cos } = Math;
const bell = (x) => Math.exp(-x * x);
export const seam = 72;
export function topology() {
  const skin = [],
    bridges = [],
    caps = [];
  for (let i = 0; i < segments; i++) {
    for (let j = 0; j < sides; j++) {
      const a = i * (sides + 1) + j,
        b = a + sides + 1;
      const boundary = j % 16 === 15;
      (boundary ? bridges : skin).push(a, b, a + 1, a + 1, b, b + 1);
      // Join the final segment of each 16-sided cord back to its first
      // vertex when the shell opens. No open seams seen from underneath.
      if (boundary) caps.push(a, b, a - 15, a - 15, b, b - 15);
    }
  }
  return { whole: new Uint16Array(skin.concat(bridges)), cords: new Uint16Array(skin.concat(caps)) };
}

export function signalForm() {
  const surface = new Float32Array((segments + 1) * (sides + 1) * 4);
  // Store the section basis once. A fluted ellipse follows the spine, with
  // a raised enamel band between two narrow recesses.
  const profile = Array.from({ length: sides + 1 }, (_, j) => {
    const v = j / sides,
      a = v * turn,
      d = Math.abs(j - seam);
    const band = j >= 64 && j < 80 ? 1 : 0;
    const ridge = 1 + 0.047 * band - 0.072 * bell((d - 10) / 1.2);
    const spine = ((Math.floor((j % 96) / 16) + 0.5) * turn) / 6;
    const small = (j * turn) / 16;
    return {
      bx: cos(spine),
      by: sin(spine),
      rx: cos(small),
      ry: sin(small),
      c: cos(a) * ridge,
      s: sin(a) * ridge,
      c3: cos(3 * a),
      s3: sin(3 * a),
      c5: cos(5 * a),
      s5: sin(5 * a),
      band,
      side: band > 0.5 ? 1 : -1,
      arc: cos(a * 2),
      arcY: sin(a * 2),
    };
  });
  function update(time, [ring, split, echo, pulse], apart = 0) {
    const t = 0.29 * time;
    for (let i = 0; i <= segments; i++) {
      const u = (i * turn) / segments,
        x = (i * 2) / segments - 1;
      const cu = cos(u),
        su = sin(u),
        d = 2 * u + 0.35;
      const radius = 0.682 + 0.071 * sin(3 * u - 0.35 * t) + 0.043 * cos(5 * u + 0.42 * t);
      const px = radius * cu + 0.042 * sin(d + 0.3 * t);
      const py = radius * su + 0.086 * sin(d - 0.42 * t);
      const pz = 0.31 * sin(d + 0.45 * sin(t)) + 0.074 * cos(3 * u - t * 0.4);
      const twist = 2 * u + 0.45 * sin(3 * u + t * 0.62) + 0.18 * cos(2 * u - t) + 0.42 * sin(t * 0.8) + 0.38;
      const ca = cos(twist),
        sa = sin(twist);
      const wide = 0.36 + 0.113 * sin(3 * u + 0.18 - 0.59 * t) + 0.045 * sin(5 * u + 0.4 * t);
      const thin = 0.184 + 0.054 * cos(3 * u + 0.5 * t);
      const fold = 0.071 * sin(2 * u - 0.7 * t),
        roll = 0.085 * cos(2 * u - 0.7 * t);
      const ripple = 0.028 * sin(5 * u + t),
        crest = 0.036 * cos(5 * u + t);
      const branch = 0.155 * sin(4.7 * x + t * 0.72),
        lift = 0.19 + 0.39 * cos(3.5 * x + t * 0.47);
      const h1 = cos(2 * u + 0.7 * t),
        h2 = sin(2 * u + 0.7 * t);
      const fade = bell(x * 1.57);
      const waveH = 0.18 + 0.52 * fade;
      const waveA = sin(3 * u + 0.63 * t),
        waveB = cos(3 * u + 0.63 * t);
      const needle = 0.091 * sin(6 * x + 0.6 * t) + 0.79 * sin(13.5 * x) * bell(x * 3.85);
      const slope =
        (0.546 * cos(6 * x + 0.6 * t) +
          0.79 * (13.5 * cos(13.5 * x) - 2 * 3.85 * 3.85 * x * sin(13.5 * x)) * bell(x * 3.85)) /
        1.33;
      const normalY = 1 / Math.hypot(1, slope),
        normalX = -slope * normalY;
      const depthPulse = 0.16 * sin(u + t);
      let cordRadius = 0;
      for (let j = 0; j <= sides; j++) {
        const { c, s, c3, s3, c5, s5, band, side, arc, arcY, bx, by, rx, ry } = profile[j];
        if (apart && j % 16 === 0) cordRadius = 0.455 + 0.134 * band + 0.045 * sin(3 * u + by + t);
        const tube = 0.081 + 0.04 * band;
        const a =
          (wide * c + fold * s3 + roll * c3 + ripple * s5) * (1 - apart) +
          apart * ((cordRadius + tube * rx) * bx - tube * ry * by);
        const b =
          (thin * s + roll * s3 - fold * c3 + crest * c5) * (1 - apart) +
          apart * ((cordRadius * 0.91 + tube * rx) * by + tube * ry * bx);
        const radial = ca * a - sa * b;
        const shellX = px + radial * cu,
          shellY = py + radial * su;
        const shellZ = pz + sa * a + ca * b;
        const tubeX = c * h1 - s * h2,
          tubeY = s * h1 + c * h2;
        // The source opens into two branches. The echo fans the pleats
        // apart, then the finding gathers them into a single tight pulse.
        const wave = waveH * (waveA * (0.58 + 0.46 * c) + waveB * 0.69 * s);
        const lineWidth = 0.069 * tubeX + 0.019 * arc;
        const sx =
          ring * shellX + split * 1.34 * x + echo * 1.25 * x + pulse * (1.33 * x + normalX * lineWidth);
        const sy =
          ring * shellY +
          split * (branch + side * lift + 0.135 * tubeX) +
          echo * (wave + 0.137 * tubeX) +
          pulse * (needle + normalY * lineWidth);
        const sz =
          ring * shellZ +
          split * (0.17 * side + 0.235 * tubeY) +
          echo * (0.45 * tubeY + 0.104 * arcY) +
          pulse * (0.087 * tubeY + depthPulse);
        const idx = (i * (sides + 1) + j) * 4;
        surface[idx] = sx;
        surface[idx + 1] = sy;
        surface[idx + 2] = sz;
        surface[idx + 3] = band;
      }
    }
    return surface;
  }
  return { update, surface };
}

// Column-major orthonormal basis, shared with the projected citation.
export function viewBasis(yaw, pitch, roll) {
  const a = cos(yaw),
    b = sin(yaw),
    c = cos(pitch),
    d = sin(pitch),
    e = cos(roll),
    f = sin(roll);
  return [
    a * e - b * d * f,
    a * f + b * d * e,
    -b * c,
    -c * f,
    c * e,
    d,
    b * e + a * d * f,
    b * f - a * d * e,
    a * c,
  ];
}
