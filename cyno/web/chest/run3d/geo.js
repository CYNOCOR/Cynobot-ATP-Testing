/* Joins many small shapes into one, so a detailed object costs a single draw call. */
import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';

const white = new THREE.Color('#fff');

export class Batch {
  constructor(skinned = false) { this.parts = []; this.skinned = skinned; }

  /* matrix places the shape, color tints it, boneIndex ties it to a bone (skinned batches only). */
  add(geometry, matrix, color, boneIndex = 0) {
    const src = geometry.index ? geometry.toNonIndexed() : geometry.clone();
    const out = new THREE.BufferGeometry();
    for (const name of ['position', 'normal', 'uv']) out.setAttribute(name, src.getAttribute(name));
    if (matrix) out.applyMatrix4(matrix);
    const n = out.getAttribute('position').count;
    const existing = src.getAttribute('color');
    const c = color ? new THREE.Color(color) : white;
    const colors = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      colors[i * 3] = c.r * (existing ? existing.getX(i) : 1);
      colors[i * 3 + 1] = c.g * (existing ? existing.getY(i) : 1);
      colors[i * 3 + 2] = c.b * (existing ? existing.getZ(i) : 1);
    }
    out.setAttribute('color', new THREE.BufferAttribute(colors, 3));
    if (this.skinned) {
      const idx = new Uint16Array(n * 4), w = new Float32Array(n * 4);
      for (let i = 0; i < n; i++) { idx[i * 4] = boneIndex; w[i * 4] = 1; }
      out.setAttribute('skinIndex', new THREE.BufferAttribute(idx, 4));
      out.setAttribute('skinWeight', new THREE.BufferAttribute(w, 4));
    }
    this.parts.push(out);
    geometry.dispose();
    return this;
  }

  at(geometry, x, y, z, color, rx = 0, ry = 0, rz = 0) {
    const m = new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(rx, ry, rz)).setPosition(x, y, z);
    return this.add(geometry, m, color);
  }

  build() {
    const g = mergeGeometries(this.parts);
    this.parts.forEach((p) => p.dispose());
    this.parts = [];
    return g;
  }
}

/* A box whose texture is measured in metres instead of stretched to fit. */
export function metreBox(w, h, d, scale = 1, rows = 1, columns = 1) {
  const g = new THREE.BoxGeometry(w, h, d, columns, rows, 1);
  const uv = g.getAttribute('uv'), nor = g.getAttribute('normal'), pos = g.getAttribute('position');
  for (let i = 0; i < uv.count; i++) {
    const nx = Math.abs(nor.getX(i)), ny = Math.abs(nor.getY(i));
    const u = nx > 0.5 ? pos.getZ(i) : pos.getX(i);
    const v = ny > 0.5 ? pos.getZ(i) : pos.getY(i) + h / 2;
    uv.setXY(i, u / scale, v / scale);
  }
  return g;
}

export function seeded(seed) {
  let a = seed;
  return (lo = 0, hi = 1) => {
    a = (a * 16807) % 2147483647;
    return lo + ((a - 1) / 2147483646) * (hi - lo);
  };
}
