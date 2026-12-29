import { signalForm, topology, segments, sides, viewBasis } from './signal-form.js';
import { vertex, fragment } from './signal-material.js';

function compile(gl) {
  const program = gl.createProgram();
  for (const [type, source] of [
    [gl.VERTEX_SHADER, vertex],
    [gl.FRAGMENT_SHADER, fragment],
  ]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    const errors = gl
      .getAttachedShaders(program)
      .map((shader) => gl.getShaderInfoLog(shader))
      .join('\n');
    throw Error(errors.trim() || gl.getProgramInfoLog(program));
  }
  return program;
}

export function renderer(canvas) {
  const gl = canvas.getContext('webgl2', { alpha: true, antialias: false, powerPreference: 'low-power' });
  if (!gl) return null;
  const software = /swiftshader|llvmpipe/i.test(
    gl.getParameter(gl.getExtension('WEBGL_debug_renderer_info')?.UNMASKED_RENDERER_WEBGL || gl.RENDERER),
  );
  const program = compile(gl);
  gl.useProgram(program);
  const u = {};
  for (let i = 0; i < gl.getProgramParameter(program, gl.ACTIVE_UNIFORMS); i++) {
    const name = gl.getActiveUniform(program, i).name;
    u[name] = gl.getUniformLocation(program, name);
  }
  const form = signalForm();
  const { whole, cords } = topology();
  const indexBuffer = gl.createBuffer();
  gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, indexBuffer);
  gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, whole.byteLength + cords.byteLength, gl.STATIC_DRAW);
  gl.bufferSubData(gl.ELEMENT_ARRAY_BUFFER, 0, whole);
  gl.bufferSubData(gl.ELEMENT_ARRAY_BUFFER, whole.byteLength, cords);
  function texture(unit, format, w, h, filter) {
    const tex = gl.createTexture();
    gl.activeTexture(unit);
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texStorage2D(gl.TEXTURE_2D, 1, format, w, h);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, filter);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, filter);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    return tex;
  }
  const shadowSide = software || innerWidth < 800 ? 512 : 1024;
  texture(gl.TEXTURE0, gl.RGBA32F, sides + 1, segments + 1, gl.NEAREST);
  const map = texture(gl.TEXTURE1, gl.DEPTH_COMPONENT24, shadowSide, shadowSide, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_COMPARE_MODE, gl.COMPARE_REF_TO_TEXTURE);
  const shadows = gl.createFramebuffer();
  gl.bindFramebuffer(gl.FRAMEBUFFER, shadows);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, map, 0);
  gl.drawBuffers([gl.NONE]);
  gl.readBuffer(gl.NONE);
  if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE)
    throw Error('Depth texture unavailable');
  gl.enable(gl.DEPTH_TEST);
  gl.depthFunc(gl.LEQUAL);
  gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  gl.uniform1i(u.surface, 0);
  gl.uniform1i(u.shadowMap, 1);
  gl.uniform1i(u.density, 512);
  // On a tap, draw strand IDs through a one-pixel scissor. Depth testing
  // resolves which filament is in front, even through a tight overlap.
  const sample = new Uint8Array(4);
  function readStrand(pick, offset, w, h) {
    gl.uniform1i(u.pass, 3);
    gl.enable(gl.SCISSOR_TEST);
    const x = Math.floor(w * pick.x),
      y = h - 1 - Math.floor(h * pick.y);
    gl.scissor(x, y, 1, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.drawElements(gl.TRIANGLES, whole.length, gl.UNSIGNED_SHORT, offset);
    gl.readPixels(x, y, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, sample);
    gl.disable(gl.SCISSOR_TEST);
    return Math.round(sample[0] / 32) - 1;
  }
  function render({ x, y, time, weights, cursor, zoom, apart, locator, gate, selected, pick }) {
    const w = canvas.width,
      h = canvas.height;
    const ring = weights[0];
    const pose = viewBasis(
      x + 0.145 * Math.sin(time * 0.234),
      y + 0.425 * ring + 0.065 * Math.sin(time * 0.36),
      0.169 + ring * 0.43,
    );
    const grid = form.update(time, weights, apart);
    const centerX = gate?.x ?? 0.5,
      centerY = gate?.y ?? 0.5;
    const span =
      zoom * (gate ? fitOrbit(grid, pose, w * gate.w, h * gate.h, apart) : Math.min(w * 0.817, h * 0.841));
    const offset = apart > 0.01 ? whole.byteLength : 0;
    gl.uniform1f(u.apart, apart);
    gl.activeTexture(gl.TEXTURE0);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, sides + 1, segments + 1, gl.RGBA, gl.FLOAT, grid);
    gl.uniformMatrix3fv(u.basis, false, pose);
    gl.uniform1f(u.time, time);
    gl.uniform1f(u.split, weights[1]);
    gl.uniform2f(u.viewport, w, h);
    gl.uniform2f(u.shift, 2 * centerX - 1, 1 - 2 * centerY);
    gl.uniform1f(u.span, span);
    gl.uniform1f(u.activity, cursor[2]);
    gl.uniform2f(u.mouse, ((cursor[0] - centerX) * 2 * w) / span, ((centerY - cursor[1]) * 2 * h) / span);
    gl.uniform1f(u.focus, 0.37);
    // Directional shadow map first, then the depth-writing surface.
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, null);
    gl.bindFramebuffer(gl.FRAMEBUFFER, shadows);
    gl.viewport(0, 0, shadowSide, shadowSide);
    gl.disable(gl.BLEND);
    gl.depthMask(true);
    gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.uniform1i(u.pass, 0);
    gl.drawElements(gl.TRIANGLES, whole.length, gl.UNSIGNED_SHORT, offset);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.bindTexture(gl.TEXTURE_2D, map);
    gl.viewport(0, 0, w, h);
    if (pick) {
      selected = readStrand(pick, offset, w, h);
      pick.select(selected);
    }
    gl.uniform1i(u.selected, selected);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.uniform1i(u.pass, 1);
    gl.drawElements(gl.TRIANGLES, whole.length, gl.UNSIGNED_SHORT, offset);

    // Dust and the silver grains share the mesh depth. The far side of a
    // fold cannot wash out a surface facing the camera.
    gl.enable(gl.BLEND);
    gl.depthMask(false);
    // Keep the same grain IDs across the entire zoom range.
    const density = w < 850 ? 416 : 628;
    gl.uniform1i(u.density, density);
    gl.uniform1i(u.pass, 2);
    gl.drawArrays(gl.POINTS, 0, (2 * sides + 42) * density);
    if (locator) locator(projectSurface(pose, grid, w, h, span, weights));
  }
  return { render, software };
}

// Only zoom out when a rotating strand would otherwise cross a screen edge.
// Sample every second cross-section in the camera's perspective.
function fitOrbit(grid, basis, w, h, apart) {
  let limit = Math.min(w * 0.735, h * 0.705) / (1 + 0.23 * apart);
  for (let i = 0; i <= segments; i += 2) {
    for (let j = 0; j < sides; j += 3) {
      const idx = 4 * (i * (sides + 1) + j);
      const x = grid[idx],
        y = grid[idx + 1],
        z = grid[idx + 2];
      const depth = x * basis[2] + y * basis[5] + z * basis[8];
      const lens = 1 - depth * 0.23;
      const u = x * basis[0] + y * basis[3] + z * basis[6],
        v = x * basis[1] + y * basis[4] + z * basis[7];
      limit = Math.min(limit, (0.935 * w * lens) / Math.abs(u), (0.87 * h * lens) / Math.abs(v));
    }
  }
  return limit;
}

// Find the visible lip near the label. Each chapter follows a fixed
// cross-section, selecting the forward-facing side as the surface moves.
function projectSurface(basis, grid, width, height, span, weights) {
  const column = Math.round(
    segments * (0.65 * weights[0] + 0.51 * weights[1] + 0.43 * weights[2] + 0.565 * weights[3]),
  );
  let best = -Infinity,
    anchor;
  for (let j = 0; j < sides; j++) {
    const idx = 4 * (column * (sides + 1) + j);
    const x = grid[idx],
      y = grid[idx + 1],
      z = grid[idx + 2];
    const depth = x * basis[2] + y * basis[5] + z * basis[8];
    const scale = (span * 0.5) / (1 - depth * 0.23);
    const a = 0.5 + (scale * (x * basis[0] + y * basis[3] + z * basis[6])) / width;
    const b = 0.5 - (scale * (x * basis[1] + y * basis[4] + z * basis[7])) / height;
    const score =
      depth -
      0.61 * Math.abs(b - 0.68) -
      1.34 * Math.abs(a - 0.46) -
      (weights[1] > 0.3 && grid[idx + 3] > 0.5 ? 1.3 : 0);
    if (score > best) {
      anchor = [a, b];
      best = score;
    }
  }
  return anchor;
}
