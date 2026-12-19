import * as THREE from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'

import { LIFT_TO, TRUCK_DECK } from './timeline.ts'
import { VOYAGE_PICK } from './timeline-ha.ts'

// Thế giới 3D của landing (story 9.3): chuyển gần nguyên phần dựng cảnh của mockup
// `.working/scene0/index.html` (dòng 723–1202): vật liệu, 24 block, container instanced bảng màu
// "Rực", xe, RTG, khung chụp, STS, tàu, AGV, vệt đường đi, vật thể nhân vật. Kích thước, vật liệu,
// mã ISO và thứ tự gọi bộ số ngẫu nhiên giữ y như mockup (cùng hạt giống thì cùng bãi). Dựng một
// lần; trả mọi handle cảnh 0 cần, và cả handle cảnh 4–7 (9.4) cần, để 9.4 không phải dựng lại.

const DEG = Math.PI / 180

/* ---------- kích thước bãi (mét) ---------- */
export const C = { L: 6.058, W: 2.438, H: 2.591 }
export const BAY = 6.4
export const ROW = 2.8
/** 38 bay như cấu hình mặc định của bãi (mockup dùng 75); RTG, xe và vùng chi tiết co theo. */
export const BAYS = 38
export const ROWS = 6
export const TIERS = 4
export const LANE = 4.6
export const BLOCK_LEN = BAYS * BAY
export const STRIP = 34
export const COL_GAP = 46
export const F_X0 = -COL_GAP / 2 - BLOCK_LEN
export const H_X0 = COL_GAP / 2
export const Z0 = -200
export const QUAY_Z = Z0 - 96
export const WATER_Y = -3

export type BlockColumn = 'F' | 'H'
export interface BlockOrigin {
  x0: number
  z0: number
}
export const blockO = (col: BlockColumn, i: number): BlockOrigin => ({ x0: col === 'F' ? F_X0 : H_X0, z0: Z0 + (i - 1) * STRIP })
export const bayX = (o: BlockOrigin, bay: number): number => o.x0 + (bay - 0.5) * BAY
export const rowZ = (o: BlockOrigin, row: number): number => o.z0 + (row - 0.5) * ROW
export const laneZ = (o: BlockOrigin): number => o.z0 + ROWS * ROW + LANE / 2 + 0.3
export const legN = (o: BlockOrigin): number => o.z0 - 1.7
export const legS = (o: BlockOrigin): number => o.z0 + ROWS * ROW + LANE + 1.4

/** Container nhân vật: F5, bay 31, hàng 2, tầng 3 (ô F5-31-2-3). */
export const HERO = { col: 'F' as BlockColumn, i: 5, bay: 31, row: 2, tier: 3 }
export const HERO_COLOR_HEX = '#bfe9b0'
export const CANVAS_COLOR_HEX = '#e5e5e5'

/** Bảng màu "Rực" của mockup (`pal=vivid`), mỗi màu trọng số 1. */
const VIVID: [string, number][] = [
  ['#7e3a30', 1], ['#2f4a63', 1], ['#5a666d', 1], ['#3d6248', 1], ['#9a5530', 1], ['#c8c2b5', 1], ['#663131', 1], ['#2d5873', 1],
  ['#76797b', 1], ['#a78537', 1], ['#43525e', 1], ['#8b8478', 1], ['#c0392b', 1], ['#1f6fb2', 1], ['#e08a1e', 1], ['#2e8b57', 1],
]

interface Placement {
  x: number
  y: number
  z: number
  /** Số ngẫu nhiên tra màu (bảng màu). */
  c?: number
  r?: number
}

export interface Spreader {
  g: THREE.Group
  lamps: THREE.MeshStandardMaterial[]
  flags: THREE.Mesh[]
  locks: THREE.Mesh[]
}

export interface RopeSet {
  g: THREE.Group
  ropes: THREE.Mesh[]
}

/** Đèn khóa góc của khung chụp. */
export type LampState = 'locked' | 'landed' | 'idle'

export function setLamp(m: THREE.MeshStandardMaterial, state: LampState): void {
  if (state === 'locked') {
    m.color.set('#1fbf5b')
    m.emissive.set('#12c455')
    m.emissiveIntensity = 1.1
  } else if (state === 'landed') {
    m.color.set('#ffab00')
    m.emissive.set('#ff9500')
    m.emissiveIntensity = 1.0
  } else {
    m.color.set('#d9d4c8')
    m.emissive.set('#000000')
    m.emissiveIntensity = 0
  }
}

export function lampsTo(lamps: THREE.MeshStandardMaterial[], state: LampState): void {
  lamps.forEach((m) => setLamp(m, state))
}

export function ropesTo(set: RopeSet, x: number, z: number, top: number, bottom: number): void {
  set.ropes.forEach((r) => {
    const len = Math.max(0.1, top - bottom)
    r.scale.y = len
    r.position.set(x + r.userData.dx, bottom + len / 2, z + r.userData.dz)
  })
}

export type PortWorld = ReturnType<typeof createWorld>

/** Dựng cả cảng vào `scene`. Gọi một lần cho mỗi renderer. */
export function createWorld(scene: THREE.Scene) {
  /* ---------- tiện ích ---------- */
  const rng = ((seed: number) => () => {
    seed |= 0
    seed = (seed + 0x6d2b79f5) | 0
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  })(20261114)

  function boxAt(w: number, h: number, d: number, x: number, y: number, z: number): THREE.BufferGeometry {
    const g = new THREE.BoxGeometry(w, h, d)
    g.translate(x, y, z)
    return g
  }
  /* hộp có UV tính bằng mét, để vân gân sóng giữ đúng khoảng cách trên mọi mặt */
  function meterBox(w: number, h: number, d: number): THREE.BufferGeometry {
    const g = new THREE.BoxGeometry(w, h, d)
    const uv = g.attributes.uv
    const n = g.attributes.normal
    for (let i = 0; i < uv.count; i++) {
      const nx = Math.abs(n.getX(i))
      const ny = Math.abs(n.getY(i))
      let fw = w
      let fh = h
      if (nx > 0.5) {
        fw = d
        fh = h
      } else if (ny > 0.5) {
        fw = w
        fh = d
      }
      uv.setXY(i, uv.getX(i) * fw, uv.getY(i) * fh)
    }
    return g
  }
  function cyl(r: number, len: number, x: number, y: number, z: number, axis: 'x' | 'y' | 'z' = 'y', segments = 16): THREE.BufferGeometry {
    const g = new THREE.CylinderGeometry(r, r, len, segments)
    if (axis === 'z') g.rotateX(Math.PI / 2)
    if (axis === 'x') g.rotateZ(Math.PI / 2)
    g.translate(x, y, z)
    return g
  }
  /** Gộp hình; hình nguồn được trả ngay (bản gộp là bản sao). */
  function merged(list: THREE.BufferGeometry[]): THREE.BufferGeometry {
    const g = mergeGeometries(list, false)
    list.forEach((part) => part.dispose())
    return g
  }
  function mergeTo(list: THREE.BufferGeometry[], mat: THREE.Material, shadow = true): THREE.Mesh {
    const m = new THREE.Mesh(merged(list), mat)
    m.castShadow = shadow
    m.receiveShadow = true
    return m
  }

  /* ---------- vật liệu ---------- */
  function corrugationNormal(): THREE.CanvasTexture {
    const c = document.createElement('canvas')
    c.width = 64
    c.height = 4
    const x = c.getContext('2d')!
    const img = x.createImageData(64, 4)
    const prof = (u: number) => {
      u = u % 1
      if (u < 0.3) return 1
      if (u < 0.5) return 1 - (u - 0.3) / 0.2
      if (u < 0.8) return 0
      return (u - 0.8) / 0.2
    }
    for (let i = 0; i < 64; i++) {
      const d = ((prof((i + 1) / 64) - prof((i - 1 + 64) / 64)) * 64) / 2
      let nx = -d * 0.09
      let nz = 1
      const l = Math.hypot(nx, nz)
      nx /= l
      nz /= l
      for (let j = 0; j < 4; j++) {
        const k = (j * 64 + i) * 4
        img.data[k] = (nx * 0.5 + 0.5) * 255
        img.data[k + 1] = 128
        img.data[k + 2] = (nz * 0.5 + 0.5) * 255
        img.data[k + 3] = 255
      }
    }
    x.putImageData(img, 0, 0)
    const t = new THREE.CanvasTexture(c)
    t.wrapS = t.wrapT = THREE.RepeatWrapping
    t.colorSpace = THREE.NoColorSpace
    t.repeat.set(1 / 0.28, 1)
    t.anisotropy = 8
    return t
  }
  function concreteMap(): THREE.CanvasTexture {
    const s = 256
    const c = document.createElement('canvas')
    c.width = c.height = s
    const x = c.getContext('2d')!
    x.fillStyle = '#d3d0c9'
    x.fillRect(0, 0, s, s)
    for (let i = 0; i < 9000; i++) {
      const v = 196 + Math.floor(rng() * 26)
      x.fillStyle = `rgb(${v},${v - 2},${v - 6})`
      x.globalAlpha = 0.18
      x.fillRect(rng() * s, rng() * s, 1 + rng() * 2, 1 + rng() * 2)
    }
    x.globalAlpha = 0.35
    x.strokeStyle = '#b9b5ad'
    x.lineWidth = 1
    for (let k = 0; k <= 2; k++) {
      x.beginPath()
      x.moveTo((k * s) / 2, 0)
      x.lineTo((k * s) / 2, s)
      x.stroke()
      x.beginPath()
      x.moveTo(0, (k * s) / 2)
      x.lineTo(s, (k * s) / 2)
      x.stroke()
    }
    const t = new THREE.CanvasTexture(c)
    t.wrapS = t.wrapT = THREE.RepeatWrapping
    t.colorSpace = THREE.SRGBColorSpace
    t.anisotropy = 8
    return t
  }
  const CORR = corrugationNormal()
  const M = {
    body: new THREE.MeshStandardMaterial({ color: '#ffffff', roughness: 0.62, metalness: 0.18, normalMap: CORR, normalScale: new THREE.Vector2(1, 1) }),
    frame: new THREE.MeshStandardMaterial({ color: '#ffffff', roughness: 0.55, metalness: 0.2 }),
    steelDark: new THREE.MeshStandardMaterial({ color: '#2a2a2a', roughness: 0.5, metalness: 0.6 }),
    white: new THREE.MeshStandardMaterial({ color: '#f1efea', roughness: 0.5, metalness: 0.1 }),
    grey: new THREE.MeshStandardMaterial({ color: '#9b9993', roughness: 0.6, metalness: 0.2 }),
    graphite: new THREE.MeshStandardMaterial({ color: '#34363a', roughness: 0.55, metalness: 0.3 }),
    yellow: new THREE.MeshStandardMaterial({ color: '#f2c81e', roughness: 0.45, metalness: 0.15 }),
    rubber: new THREE.MeshStandardMaterial({ color: '#1b1b1b', roughness: 0.9, metalness: 0 }),
    glass: new THREE.MeshStandardMaterial({ color: '#2a3740', roughness: 0.08, metalness: 0.9 }),
    rope: new THREE.MeshStandardMaterial({ color: '#1e1e1e', roughness: 0.6, metalness: 0.5 }),
    ground: new THREE.MeshStandardMaterial({ color: '#ffffff', map: concreteMap(), roughness: 0.93, metalness: 0 }),
    water: new THREE.MeshStandardMaterial({ color: '#9fb0b6', roughness: 0.25, metalness: 0.1 }),
    lineW: new THREE.MeshStandardMaterial({ color: '#f4f3ef', roughness: 0.8 }),
    lineY: new THREE.MeshStandardMaterial({ color: '#e2b622', roughness: 0.8 }),
    hullDark: new THREE.MeshStandardMaterial({ color: '#25303d', roughness: 0.55, metalness: 0.3 }),
    hullRed: new THREE.MeshStandardMaterial({ color: '#7d2f26', roughness: 0.6, metalness: 0.2 }),
    building: new THREE.MeshStandardMaterial({ color: '#d9d6cf', roughness: 0.8 }),
    agv: new THREE.MeshStandardMaterial({ color: '#3b3d40', roughness: 0.5, metalness: 0.3 }),
    tractor: new THREE.MeshStandardMaterial({ color: '#3a5873', roughness: 0.45, metalness: 0.25 }),
  }

  /* ngả xám toàn bộ container trong cảnh 5 để dấu của chuyến tàu nổi lên (chỉ áp cho thân và khung container) */
  const DESAT = { value: 0 }
  for (const mat of [M.body, M.frame]) {
    mat.onBeforeCompile = (sh) => {
      sh.uniforms.uDesat = DESAT
      sh.fragmentShader =
        'uniform float uDesat;\n' +
        sh.fragmentShader.replace(
          '#include <color_fragment>',
          '#include <color_fragment>\n  float lum = dot(diffuseColor.rgb, vec3(.299, .587, .114));\n  diffuseColor.rgb = mix(diffuseColor.rgb, vec3(lum * .55 + .38), uDesat);',
        )
    }
  }

  /* ---------- hình container ---------- */
  function containerDetailGeos() {
    const { L, W, H } = C
    const body = meterBox(L - 0.14, H - 0.2, W - 0.1)
    body.translate(0, H / 2, 0)
    const f: THREE.BufferGeometry[] = []
    const post = 0.17
    const rail = 0.13
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) f.push(boxAt(post, H, post, sx * (L / 2 - post / 2), H / 2, sz * (W / 2 - post / 2)))
    for (const sz of [-1, 1]) {
      f.push(boxAt(L, rail, 0.11, 0, H - rail / 2, sz * (W / 2 - 0.055)))
      f.push(boxAt(L, 0.17, 0.13, 0, 0.085, sz * (W / 2 - 0.065)))
    }
    for (const sx of [-1, 1]) {
      f.push(boxAt(0.12, rail, W, sx * (L / 2 - 0.06), H - rail / 2, 0))
      f.push(boxAt(0.14, 0.2, W, sx * (L / 2 - 0.07), 0.1, 0))
    }
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) for (const y of [0.059, H - 0.059]) f.push(boxAt(0.178, 0.118, 0.162, sx * (L / 2 - 0.089), y, sz * (W / 2 - 0.081)))
    const d: THREE.BufferGeometry[] = []
    for (const k of [-0.78, -0.32, 0.32, 0.78]) d.push(cyl(0.024, H - 0.32, L / 2 + 0.03, H / 2, k, 'y', 8))
    for (const k of [-0.55, 0.55]) d.push(boxAt(0.05, 0.05, 0.32, L / 2 + 0.06, H * 0.48, k))
    d.push(boxAt(0.012, H - 0.3, 0.012, L / 2 - 0.065, H / 2, 0))
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) d.push(boxAt(0.11, 0.01, 0.055, sx * (L / 2 - 0.089), H + 0.001, sz * (W / 2 - 0.081)))
    return { body, frame: merged(f), dark: merged(d) }
  }
  function containerSimpleGeo(): THREE.BufferGeometry {
    const g = meterBox(C.L, C.H, C.W)
    g.translate(0, C.H / 2, 0)
    return g
  }
  const PAL = VIVID.flatMap(([c, w]) => Array<THREE.Color>(w).fill(new THREE.Color(c)))
  const palColor = (u: number) => PAL[Math.min(PAL.length - 1, Math.floor(u * PAL.length))]
  const pickColor = () => rng()

  /* ---------- xếp container cho 24 block ---------- */
  const heroO = blockO(HERO.col, HERO.i)
  const near: Placement[] = []
  const far: Placement[] = []
  const tmp = new THREE.Object3D()
  /* chiều cao chồng gần nhau theo từng bay, như bãi thật xếp theo lô, thay vì ngẫu nhiên từng ô */
  const bayBase: Record<string, number> = {}
  function stackHeight(col: BlockColumn, i: number, bay: number): number {
    const key = col + i + ':' + bay
    if (!(key in bayBase)) {
      const blockFill = 0.55 + 0.35 * Math.abs(Math.sin(i * 1.7 + (col === 'H' ? 2.1 : 0.4)))
      const run = Math.sin(bay * 0.21 + i * 1.3) * 0.5 + 0.5
      bayBase[key] = rng() < blockFill ? Math.max(1, Math.round(1.5 + run * 2.4)) : 0
    }
    let h = bayBase[key]
    if (h > 0 && rng() < 0.22) h += rng() < 0.5 ? -1 : 1
    return Math.max(0, Math.min(h, TIERS))
  }
  for (const col of ['F', 'H'] as const)
    for (let i = 1; i <= 12; i++) {
      const o = blockO(col, i)
      for (let bay = 1; bay <= BAYS; bay++) {
        for (let row = 1; row <= ROWS; row++) {
          let h = stackHeight(col, i, bay)
          if (col === HERO.col && i === HERO.i && bay === HERO.bay && row === HERO.row) h = 2
          if (col === HERO.col && i === HERO.i && Math.abs(bay - HERO.bay) <= 1 && row >= 5) h = Math.min(h, 2)
          const isNear = col === 'F' && i >= 4 && i <= 6 && bay >= 16
          for (let t = 1; t <= h; t++) {
            const c = pickColor()
            ;(isNear ? near : far).push({ x: bayX(o, bay), y: (t - 1) * C.H, z: rowZ(o, row), c, r: rng() < 0.5 ? 0 : Math.PI })
          }
        }
      }
    }

  /* ---------- mặt đất, nước, vạch sơn ---------- */
  const world = new THREE.Group()
  scene.add(world)
  {
    const gw = 3200
    const gd = 1900
    const g = new THREE.PlaneGeometry(gw, gd)
    g.rotateX(-Math.PI / 2)
    const uv = g.attributes.uv
    for (let k = 0; k < uv.count; k++) uv.setXY(k, (uv.getX(k) * gw) / 12, (uv.getY(k) * gd) / 12)
    const ground = new THREE.Mesh(g, M.ground)
    ground.receiveShadow = true
    ground.position.set(0, 0, QUAY_Z + gd / 2)
    world.add(ground)
    const water = new THREE.Mesh(new THREE.PlaneGeometry(6000, 3000).rotateX(-Math.PI / 2), M.water)
    water.position.set(0, WATER_Y, QUAY_Z - 1500)
    world.add(water)
    const edge = new THREE.Mesh(new THREE.BoxGeometry(gw, 3.2, 1.6), M.graphite)
    edge.position.set(0, -1.6, QUAY_Z + 0.8)
    world.add(edge)
    const lw: THREE.BufferGeometry[] = []
    const ly: THREE.BufferGeometry[] = []
    for (const col of ['F', 'H'] as const)
      for (let i = 1; i <= 12; i++) {
        const o = blockO(col, i)
        const x0 = o.x0
        const x1 = o.x0 + BLOCK_LEN
        const zs = o.z0 - 0.3
        const ze = o.z0 + ROWS * ROW + 0.3
        const cx = (x0 + x1) / 2
        lw.push(boxAt(BLOCK_LEN, 0.02, 0.14, cx, 0.01, zs), boxAt(BLOCK_LEN, 0.02, 0.14, cx, 0.01, ze))
        for (let bay = 0; bay <= BAYS; bay += 1) lw.push(boxAt(0.1, 0.02, ROWS * ROW + 0.6, x0 + bay * BAY, 0.011, (zs + ze) / 2))
        ly.push(
          boxAt(BLOCK_LEN, 0.02, 0.16, cx, 0.012, laneZ(o) + LANE / 2 - 0.1),
          boxAt(BLOCK_LEN, 0.02, 0.12, cx, 0.012, legN(o)),
          boxAt(BLOCK_LEN, 0.02, 0.12, cx, 0.012, legS(o)),
        )
      }
    world.add(mergeTo(lw, M.lineW, false), mergeTo(ly, M.lineY, false))
  }

  /* ---------- instance container ---------- */
  function instanced(geo: THREE.BufferGeometry, mat: THREE.Material, list: Placement[], shadow = true): THREE.InstancedMesh {
    const m = new THREE.InstancedMesh(geo, mat, list.length)
    list.forEach((p, k) => {
      tmp.position.set(p.x, p.y, p.z)
      tmp.rotation.set(0, p.r || 0, 0)
      tmp.updateMatrix()
      m.setMatrixAt(k, tmp.matrix)
      if (p.c !== undefined) m.setColorAt(k, palColor(p.c))
    })
    m.instanceMatrix.needsUpdate = true
    if (m.instanceColor) m.instanceColor.needsUpdate = true
    m.castShadow = shadow
    m.receiveShadow = true
    m.computeBoundingSphere()
    return m
  }
  const DET = containerDetailGeos()

  /* ---------- xe đầu kéo + rơ-moóc 20 ft ---------- */
  function truckGroup(): THREE.Group {
    const g = new THREE.Group()
    const dark: THREE.BufferGeometry[] = []
    const paint: THREE.BufferGeometry[] = []
    const tyres: THREE.BufferGeometry[] = []
    const glass: THREE.BufferGeometry[] = []
    dark.push(boxAt(7.2, 0.26, 0.16, 0, 1.2, -0.5), boxAt(7.2, 0.26, 0.16, 0, 1.2, 0.5))
    for (const x of [-3, -1.5, 0, 1.5, 3]) dark.push(boxAt(0.14, 0.2, 2.3, x, 1.28, 0))
    for (const x of [-2.6, -1.4]) for (const z of [-1.0, 1.0]) tyres.push(cyl(0.5, 0.5, x, 0.5, z, 'z', 18))
    const tx = 5.0
    paint.push(boxAt(2.1, 2.3, 2.45, tx + 0.4, 2.35, 0), boxAt(1.3, 1.1, 2.3, tx + 1.9, 1.35, 0))
    glass.push(boxAt(0.04, 1.0, 2.1, tx + 1.47, 2.9, 0))
    dark.push(boxAt(3.6, 0.3, 1.0, tx, 0.95, 0), boxAt(0.6, 0.5, 0.6, tx - 0.9, 1.0, -1.05))
    for (const x of [tx - 0.6, tx + 1.8]) for (const z of [-1.0, 1.0]) tyres.push(cyl(0.52, 0.5, x, 0.52, z, 'z', 18))
    g.add(mergeTo(dark, M.steelDark), mergeTo(paint, M.tractor), mergeTo(tyres, M.rubber), mergeTo(glass, M.glass))
    return g
  }

  /* ---------- RTG ---------- */
  const RTG = { W: 7.4, S: legS(heroO) - legN(heroO), TOP: 19.2 }
  function rtgStatic(): THREE.Group {
    const { W, S, TOP } = RTG
    const g = new THREE.Group()
    const white: THREE.BufferGeometry[] = []
    const grey: THREE.BufferGeometry[] = []
    const tyres: THREE.BufferGeometry[] = []
    const hubs: THREE.BufferGeometry[] = []
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) white.push(boxAt(0.95, TOP - 1.8, 0.8, (sx * W) / 2, 1.8 + (TOP - 1.8) / 2, (sz * S) / 2))
    for (const sz of [-1, 1]) {
      white.push(boxAt(W + 1.3, 1.15, 0.95, 0, TOP - 0.58, (sz * S) / 2))
      grey.push(boxAt(W + 2.6, 1.0, 1.05, 0, 1.3, (sz * S) / 2))
    }
    for (const sx of [-1, 1]) white.push(boxAt(1.0, 1.35, S + 1.8, (sx * W) / 2, TOP + 0.68, 0))
    for (const sx of [-1, 1])
      for (const sz of [-1, 1]) {
        const brace = new THREE.BoxGeometry(0.32, 5.2, 0.32)
        brace.rotateZ(sx * 38 * DEG)
        brace.translate(sx * (W / 2 - 1.55), TOP - 2.6, (sz * S) / 2)
        white.push(brace)
      }
    white.push(boxAt(W - 0.6, 2.7, 4.6, 0, TOP + 2.7, S / 2 - 3.2))
    grey.push(boxAt(W - 0.2, 0.25, 5.2, 0, TOP + 1.38, S / 2 - 3.2))
    for (const sx of [-1, 1])
      for (const sz of [-1, 1])
        for (const dx of [-1, 1]) {
          tyres.push(cyl(0.82, 0.62, (sx * W) / 2 + dx * 1.05, 0.82, (sz * S) / 2, 'z', 22))
          hubs.push(cyl(0.36, 0.66, (sx * W) / 2 + dx * 1.05, 0.82, (sz * S) / 2, 'z', 12))
        }
    g.add(mergeTo(white, M.white), mergeTo(grey, M.grey), mergeTo(tyres, M.rubber), mergeTo(hubs, M.grey))
    return g
  }
  function trolleyGroup(): THREE.Group {
    const { W, TOP } = RTG
    const g = new THREE.Group()
    const white: THREE.BufferGeometry[] = []
    const dark: THREE.BufferGeometry[] = []
    const glass: THREE.BufferGeometry[] = []
    const frame: THREE.BufferGeometry[] = []
    white.push(boxAt(W + 0.7, 1.5, 4.0, 0, TOP + 2.1, 0))
    dark.push(cyl(0.55, 3.2, 0, TOP + 2.95, -0.9, 'x', 16), cyl(0.55, 3.2, 0, TOP + 2.95, 0.9, 'x', 16))
    frame.push(boxAt(2.3, 2.4, 2.4, W / 2 - 1.5, TOP - 1.35, 1.7), boxAt(0.4, 1.7, 0.4, W / 2 - 1.5, TOP + 0.2, 1.7))
    glass.push(
      boxAt(2.1, 1.6, 0.05, W / 2 - 1.5, TOP - 1.2, 2.92),
      boxAt(0.05, 1.6, 2.0, W / 2 - 0.33, TOP - 1.2, 1.7),
      boxAt(1.9, 0.05, 1.9, W / 2 - 1.5, TOP - 2.56, 1.7),
    )
    g.add(mergeTo(white, M.white), mergeTo(dark, M.graphite), mergeTo(frame, M.graphite), mergeTo(glass, M.glass))
    return g
  }
  function spreaderGroup(): Spreader {
    /* khung chụp 20 ft: hai dầm dọc mảnh, hai dầm đầu, bốn hộp khóa ở góc, khung giữa và đầu móc */
    const g = new THREE.Group()
    const y: THREE.BufferGeometry[] = []
    const dark: THREE.BufferGeometry[] = []
    const steel: THREE.BufferGeometry[] = []
    const hx = C.L / 2 - 0.089
    const hz = C.W / 2 - 0.081
    const top = 0.5
    for (const sz of [-1, 1]) {
      y.push(boxAt(C.L - 0.55, 0.3, 0.24, 0, top, sz * 0.58))
      y.push(boxAt(C.L - 0.7, 0.05, 0.3, 0, top + 0.17, sz * 0.58))
    }
    for (const sx of [-1, 1]) y.push(boxAt(0.34, 0.36, C.W - 0.16, sx * (hx - 0.06), top - 0.02, 0))
    y.push(boxAt(1.1, 0.36, 1.5, 0, top + 0.02, 0))
    y.push(boxAt(1.25, 0.3, 0.72, 0, 1.5, 0), boxAt(0.9, 0.08, 0.5, 0, 1.69, 0))
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) steel.push(boxAt(0.07, 0.78, 0.07, sx * 0.4, 1.0, sz * 0.26))
    const housings: { x: number; z: number; sx: number; sz: number }[] = []
    for (const sx of [-1, 1])
      for (const sz of [-1, 1]) {
        y.push(boxAt(0.5, 0.44, 0.46, sx * hx, 0.24, sz * hz), boxAt(0.42, 0.1, 0.38, sx * hx, 0.5, sz * hz))
        const f1 = new THREE.BoxGeometry(0.035, 0.62, 0.42)
        f1.translate(0, -0.31, 0)
        f1.rotateZ(sx * -24 * DEG)
        f1.translate(sx * (hx + 0.26), 0.2, sz * hz)
        dark.push(f1)
        const f2 = new THREE.BoxGeometry(0.42, 0.62, 0.035)
        f2.translate(0, -0.31, 0)
        f2.rotateX(sz * 24 * DEG)
        f2.translate(sx * hx, 0.2, sz * (hz + 0.24))
        dark.push(f2)
        housings.push({ x: sx * hx, z: sz * hz, sx, sz })
      }
    g.add(mergeTo(y, M.yellow), mergeTo(dark, M.graphite), mergeTo(steel, M.steelDark))
    const lamps: THREE.MeshStandardMaterial[] = []
    const flags: THREE.Mesh[] = []
    const locks: THREE.Mesh[] = []
    housings.forEach((h) => {
      const lm = new THREE.MeshStandardMaterial({ color: '#d9d4c8', emissive: '#000000', roughness: 0.35 })
      const lamp = new THREE.Mesh(new THREE.SphereGeometry(0.11, 16, 10), lm)
      lamp.position.set(h.x - h.sx * 0.1, 0.64, h.z - h.sz * 0.08)
      g.add(lamp)
      lamps.push(lm)
      const flag = new THREE.Mesh(new THREE.BoxGeometry(0.26, 0.05, 0.06), M.graphite)
      flag.position.set(h.x + h.sx * 0.05, 0.58, h.z + h.sz * 0.07)
      g.add(flag)
      flags.push(flag)
      const tl = new THREE.Mesh(new THREE.ConeGeometry(0.07, 0.16, 6), M.steelDark)
      tl.rotation.x = Math.PI
      tl.position.set(h.x, -0.08, h.z)
      g.add(tl)
      locks.push(tl)
    })
    g.traverse((o) => {
      if ((o as THREE.Mesh).isMesh) {
        o.castShadow = true
        o.receiveShadow = true
      }
    })
    return { g, lamps, flags, locks }
  }
  function ropeSet(): RopeSet {
    const g = new THREE.Group()
    const ropes: THREE.Mesh[] = []
    for (const dx of [-0.55, 0.55])
      for (const dz of [-0.45, 0.45]) {
        const r = new THREE.Mesh(new THREE.CylinderGeometry(0.03, 0.03, 1, 6), M.rope)
        r.userData = { dx, dz }
        r.castShadow = true
        g.add(r)
        ropes.push(r)
      }
    return { g, ropes }
  }

  /* ---------- STS, tàu, AGV, cổng ---------- */
  function stsGroup(): THREE.Group {
    const g = new THREE.Group()
    const w: THREE.BufferGeometry[] = []
    const gr: THREE.BufferGeometry[] = []
    const dark: THREE.BufferGeometry[] = []
    const red: THREE.BufferGeometry[] = []
    const gauge = 30
    const sp = 17
    const H = 44
    for (const sx of [-1, 1]) for (const z of [0, gauge]) w.push(boxAt(1.4, H, 1.4, (sx * sp) / 2, H / 2, z))
    for (const z of [0, gauge]) w.push(boxAt(sp + 2, 1.6, 1.6, 0, H, z))
    for (const sx of [-1, 1]) w.push(boxAt(1.6, 1.8, gauge + 2, (sx * sp) / 2, H, gauge / 2), boxAt(1.2, 1.2, gauge, (sx * sp) / 2, 13, gauge / 2))
    for (const sx of [-1, 1]) w.push(boxAt(1.4, 3.2, 92, sx * 2.3, H + 3.4, gauge - 46 + 6))
    gr.push(boxAt(6, 4, 9, 0, H + 7, gauge + 6))
    for (const sx of [-1, 1]) {
      const a = new THREE.BoxGeometry(1.1, 30, 1.1)
      a.rotateX(-12 * DEG)
      a.translate(sx * 2.3, H + 18, gauge - 3)
      w.push(a)
    }
    const tip = new THREE.Vector3(0, H + 4, gauge - 86)
    const apex = new THREE.Vector3(0, H + 32, gauge - 6)
    for (const sx of [-1, 1]) {
      const st = new THREE.CylinderGeometry(0.12, 0.12, apex.distanceTo(tip), 6)
      st.translate(0, apex.distanceTo(tip) / 2, 0)
      const dir = tip.clone().sub(apex).normalize()
      st.applyQuaternion(new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir))
      st.translate(sx * 1.6, apex.y, apex.z)
      dark.push(st)
    }
    red.push(boxAt(1.5, 1.2, 1.5, 0, H + 33, gauge - 6))
    gr.push(boxAt(3.4, 2.6, 4.2, 0, H + 0.8, gauge - 40))
    g.add(mergeTo(w, M.white), mergeTo(gr, M.grey), mergeTo(dark, M.rope), mergeTo(red, M.hullRed))
    return g
  }
  function shipGroup(len: number, beam: number): { g: THREE.Group; list: Placement[] } {
    const g = new THREE.Group()
    const sh = new THREE.Shape()
    const b = beam / 2
    sh.moveTo(0, -b * 0.92)
    sh.lineTo(len - 34, -b)
    sh.quadraticCurveTo(len - 6, -b * 0.8, len, 0)
    sh.quadraticCurveTo(len - 6, b * 0.8, len - 34, b)
    sh.lineTo(0, b * 0.92)
    sh.lineTo(0, -b * 0.92)
    const mk = (depth: number, mat: THREE.Material, y0: number) => {
      const e = new THREE.ExtrudeGeometry(sh, { depth, bevelEnabled: false })
      e.rotateX(-Math.PI / 2)
      e.translate(0, y0, 0)
      const m = new THREE.Mesh(e, mat)
      m.receiveShadow = true
      m.castShadow = true
      return m
    }
    g.add(mk(2.0, M.hullRed, WATER_Y - 1.2), mk(9.2, M.hullDark, WATER_Y + 0.8))
    const bridge = [boxAt(14, 22, beam * 0.86, 22, WATER_Y + 10 + 11, 0), boxAt(4, 8, 4, 22, WATER_Y + 10 + 26, 0)]
    g.add(mergeTo(bridge, M.white))
    const deck = WATER_Y + 10
    const list: Placement[] = []
    for (let x = 38; x < len - 40; x += 6.6) {
      const rows = Math.floor(beam / 2.55) - 1
      const tiers = 3 + Math.floor(rng() * 4)
      for (let r = 0; r < rows; r++)
        for (let t = 0; t < tiers; t++)
          if (rng() < 0.92) list.push({ x, y: deck + t * C.H, z: (r - (rows - 1) / 2) * 2.55, c: pickColor(), r: 0 })
    }
    return { g, list }
  }

  /* ---------- dựng thế giới ---------- */
  world.add(instanced(DET.body, M.body, near), instanced(DET.frame, M.frame, near), instanced(DET.dark, M.steelDark, near, false))
  const extra: Placement[] = []
  const statics = new THREE.Group()
  world.add(statics)
  const rtgProto = rtgStatic()
  const trolleyProto = trolleyGroup()
  const rtgSpots: { col: BlockColumn; i: number; bay: number }[] = []
  for (const col of ['F', 'H'] as const)
    for (let i = 1; i <= 12; i++) {
      const n = 1 + (rng() < 0.35 ? 1 : 0)
      for (let k = 0; k < n; k++) rtgSpots.push({ col, i, bay: 3 + Math.floor(rng() * 33) })
    }
  for (const s of rtgSpots) {
    if (s.col === HERO.col && s.i === HERO.i) continue
    const o = blockO(s.col, s.i)
    const r = rtgProto.clone()
    const t = trolleyProto.clone()
    r.position.set(bayX(o, s.bay), 0, (legN(o) + legS(o)) / 2)
    t.position.z = (rng() - 0.5) * 12
    r.add(t)
    statics.add(r)
  }
  const truckProto = truckGroup()
  for (let k = 0; k < 16; k++) {
    const col: BlockColumn = rng() < 0.5 ? 'F' : 'H'
    const i = 1 + Math.floor(rng() * 12)
    if (col === 'F' && i === HERO.i) continue
    const o = blockO(col, i)
    const bay = 2 + Math.floor(rng() * 35)
    const tr = truckProto.clone()
    tr.position.set(bayX(o, bay), 0, laneZ(o))
    statics.add(tr)
    if (rng() < 0.7) extra.push({ x: bayX(o, bay) - 0.3, y: 1.45, z: laneZ(o), c: pickColor() })
  }
  const stsX = [-420, -332.8, -240, 30, 140, 250, 360]
  for (const x of stsX) {
    const s = stsGroup()
    s.position.set(x, 0, QUAY_Z + 6)
    statics.add(s)
  }
  const shipA = shipGroup(176, 27)
  shipA.g.position.set(-450, 0, QUAY_Z - 4 - 14)
  statics.add(shipA.g)
  shipA.list.forEach((p) => extra.push({ x: p.x - 450, y: p.y, z: p.z + QUAY_Z - 18, c: p.c, r: p.r }))
  const shipB = shipGroup(300, 46)
  shipB.g.position.set(-20, 0, QUAY_Z - 4 - 23)
  statics.add(shipB.g)
  shipB.list.forEach((p) => extra.push({ x: p.x - 20, y: p.y, z: p.z + QUAY_Z - 27, c: p.c, r: p.r }))
  for (let k = 0; k < 9; k++) {
    const x = -460 + k * 105 + rng() * 30
    const z = QUAY_Z + 40 + rng() * 40
    const a = truckProto.clone()
    const dir = k % 2 ? 1 : -1
    a.position.set(x + 0.3 * dir, 0, z)
    a.rotation.y = dir > 0 ? 0 : Math.PI
    statics.add(a)
    extra.push({ x, y: 1.45, z, c: pickColor() })
  }
  /* cổng */
  const GATE = new THREE.Vector3(40, 0, Z0 + 11 * STRIP + 80)
  {
    const gx = GATE.x
    const gz = GATE.z
    const parts = [boxAt(170, 0.8, 22, gx, 7.2, gz)]
    for (let x = -80; x <= 80; x += 16) for (const z of [-9, 9]) parts.push(boxAt(0.6, 7, 0.6, gx + x, 3.5, gz + z))
    for (let x = -72; x <= 72; x += 16) parts.push(boxAt(2.2, 2.6, 2.2, gx + x, 1.3, gz))
    statics.add(mergeTo(parts, M.building))
    statics.add(mergeTo([boxAt(250, 11, 54, -360, 5.5, Z0 + 11 * STRIP + 70), boxAt(40, 14, 24, 220, 7, Z0 + 11 * STRIP + 62)], M.building))
  }
  world.add(instanced(containerSimpleGeo(), M.body, far.concat(extra)))

  /* ---------- vật thể nhân vật: RTG, xe, container, khung chụp ---------- */
  const hero = new THREE.Group()
  world.add(hero)
  const heroX = bayX(heroO, HERO.bay)
  const heroLaneZ = laneZ(heroO)
  const rtgCZ = (legN(heroO) + legS(heroO)) / 2
  const hRTG = rtgProto.clone()
  hRTG.position.set(heroX, 0, rtgCZ)
  hero.add(hRTG)
  const hTrolley = trolleyProto.clone()
  hTrolley.position.z = heroLaneZ - rtgCZ
  hRTG.add(hTrolley)
  const hTruck = truckProto.clone()
  hTruck.position.set(heroX - 0.3, 0, heroLaneZ)
  hero.add(hTruck)
  const HERO_COLOR = new THREE.Color(HERO_COLOR_HEX)
  const heroBody = new THREE.MeshStandardMaterial({ color: HERO_COLOR, roughness: 0.55, metalness: 0.15, normalMap: CORR })
  const heroFrame = new THREE.MeshStandardMaterial({ color: HERO_COLOR.clone().multiplyScalar(0.93), roughness: 0.5, metalness: 0.2 })
  const box = new THREE.Group()
  box.add(new THREE.Mesh(DET.body, heroBody), new THREE.Mesh(DET.frame, heroFrame), new THREE.Mesh(DET.dark, M.steelDark))
  box.traverse((o) => {
    if ((o as THREE.Mesh).isMesh) {
      o.castShadow = true
      o.receiveShadow = true
    }
  })
  function markingTexture(lines: [string, number, number, number?][], w: number, h: number): THREE.CanvasTexture {
    const c = document.createElement('canvas')
    c.width = w
    c.height = h
    const x = c.getContext('2d')!
    x.fillStyle = '#1d2a22'
    lines.forEach(([t, size, yy, weight]) => {
      x.font = `${weight || 700} ${size}px "Inter", Arial, sans-serif`
      x.fillText(t, 10, yy)
    })
    const t = new THREE.CanvasTexture(c)
    t.colorSpace = THREE.SRGBColorSpace
    t.anisotropy = 8
    return t
  }
  function decal(tex: THREE.Texture, w: number, h: number): THREE.Mesh {
    return new THREE.Mesh(
      new THREE.PlaneGeometry(w, h),
      new THREE.MeshStandardMaterial({ map: tex, transparent: true, roughness: 0.6, polygonOffset: true, polygonOffsetFactor: -2 }),
    )
  }
  const doorMark = decal(markingTexture([['TCXU 075954 3', 58, 64], ['22G1', 46, 128], ['MAX GROSS 30.480 KG', 26, 176, 500]], 520, 200), 1.25, 0.48)
  doorMark.rotation.y = Math.PI / 2
  doorMark.position.set(C.L / 2 + 0.062, C.H - 0.62, -0.55)
  box.add(doorMark)
  const sideMark = decal(markingTexture([['TCXU 075954 3', 58, 64], ['22G1', 46, 126]], 520, 150), 1.5, 0.44)
  sideMark.rotation.y = Math.PI
  sideMark.position.set(C.L / 2 - 1.05, C.H - 0.55, -(C.W / 2 - 0.03))
  box.add(sideMark)
  /* cửa container quay về đuôi xe (phía tây), đúng như khi rơ-moóc chở hàng */
  const boxPivot = new THREE.Group()
  box.rotation.y = Math.PI
  boxPivot.add(box)
  hero.add(boxPivot)
  const sp = spreaderGroup()
  hero.add(sp.g)
  const rs = ropeSet()
  hero.add(rs.g)
  /* dấu ô vừa đặt ở cảnh 4: viền xanh quanh container và mặt trên phủ xanh nhạt */
  const ROW2_Z = rowZ(heroO, HERO.row)
  const SLOT_Y = (HERO.tier - 1) * C.H
  const slotMark = new THREE.Group()
  const slotEdges = new THREE.LineSegments(
    new THREE.EdgesGeometry(new THREE.BoxGeometry(C.L + 0.24, C.H + 0.16, C.W + 0.24)),
    new THREE.LineBasicMaterial({ color: '#1f9d55', transparent: true, opacity: 0 }),
  )
  slotEdges.position.y = C.H / 2
  const slotTop = new THREE.Mesh(
    new THREE.PlaneGeometry(C.L + 0.2, C.W + 0.2).rotateX(-Math.PI / 2),
    new THREE.MeshBasicMaterial({ color: '#7fd99a', transparent: true, opacity: 0, depthWrite: false }),
  )
  slotTop.position.y = C.H + 0.06
  slotMark.add(slotEdges, slotTop)
  slotMark.position.set(heroX, SLOT_Y, ROW2_Z)
  slotMark.visible = false
  hero.add(slotMark)

  /* cảnh 5: dấu bị giữ quanh container nhân vật (đỏ, rồi xanh khi gỡ) và mặt trên của 41 container cùng chuyến */
  const holdMark = new THREE.Group()
  const holdEdges = new THREE.LineSegments(
    new THREE.EdgesGeometry(new THREE.BoxGeometry(C.L + 0.3, C.H + 0.2, C.W + 0.3)),
    new THREE.LineBasicMaterial({ color: '#c0392b', transparent: true, opacity: 0 }),
  )
  holdEdges.position.y = C.H / 2
  const holdTop = new THREE.Mesh(
    new THREE.PlaneGeometry(C.L + 0.26, C.W + 0.26).rotateX(-Math.PI / 2),
    new THREE.MeshBasicMaterial({ color: '#e0574a', transparent: true, opacity: 0, depthWrite: false }),
  )
  holdTop.position.y = C.H + 0.07
  holdMark.add(holdEdges, holdTop)
  holdMark.position.set(heroX, SLOT_Y, ROW2_Z)
  holdMark.visible = false
  hero.add(holdMark)
  const voyage = (() => {
    const tops = new Map<string, Placement>()
    for (const p of near) {
      if (p.z < heroO.z0 - 0.5 || p.z > heroO.z0 + ROWS * ROW + 0.5) continue
      const bay = Math.round((p.x - heroO.x0) / BAY + 0.5)
      if (bay < 24 || bay > 38) continue
      if (bay === HERO.bay && Math.abs(p.z - ROW2_Z) < 0.5) continue
      const key = bay + ':' + Math.round(p.z * 10)
      const cur = tops.get(key)
      if (!cur || p.y > cur.y) tops.set(key, p)
    }
    const all = [...tops.values()]
    const pick: Placement[] = []
    while (pick.length < VOYAGE_PICK && all.length) pick.push(all.splice(Math.floor(rng() * all.length), 1)[0])
    pick.sort((a, b) => a.x - b.x || a.z - b.z)
    const mesh = new THREE.InstancedMesh(
      new THREE.PlaneGeometry(C.L * 0.94, C.W * 0.86).rotateX(-Math.PI / 2),
      new THREE.MeshBasicMaterial({ color: '#2fcf63', transparent: true, opacity: 0.85, depthWrite: false }),
      pick.length,
    )
    mesh.visible = false
    mesh.frustumCulled = false
    world.add(mesh)
    return { pick, mesh }
  })()
  function setVoyage(revealed: number): void {
    voyage.pick.forEach((p, i) => {
      const s = i < revealed ? 1 : 0
      tmp.position.set(p.x, p.y + C.H + 0.06, p.z)
      tmp.rotation.set(0, 0, 0)
      tmp.scale.set(s, 1, s)
      tmp.updateMatrix()
      voyage.mesh.setMatrixAt(i, tmp.matrix)
    })
    tmp.scale.set(1, 1, 1)
    voyage.mesh.instanceMatrix.needsUpdate = true
    voyage.mesh.visible = revealed > 0
  }

  /* cảnh 6: AGV chở container (chỉ là hình ảnh), xe con và khung chụp của STS QC17, ô đích trên tàu */
  const AGV_Y = 1.45 /* mặt khung sườn, bằng TRUCK_DECK */
  const SHIP = (() => {
    const lx = 117.2
    let top = WATER_Y + 10
    shipA.list.forEach((p) => {
      if (Math.abs(p.x - lx) < 0.2 && Math.abs(p.z) < 0.2) top = Math.max(top, p.y + C.H)
    })
    return { x: lx - 450, z: QUAY_Z - 18, y: top }
  })()
  const STS_X = SHIP.x
  const STS_LAND_Z = QUAY_Z + 20
  const BOOM_Y = 44 + 3.4 - 1.6
  const heroAgv = truckProto.clone() /* cùng kiểu xe khung sườn + đầu kéo như xe ngoài */
  heroAgv.visible = false
  hero.add(heroAgv)
  const stsSp = spreaderGroup()
  stsSp.g.visible = false
  hero.add(stsSp.g)
  const stsRopes = ropeSet()
  stsRopes.g.visible = false
  hero.add(stsRopes.g)
  const stsTrolley = new THREE.Mesh(new THREE.BoxGeometry(4, 2.2, 5), M.grey)
  stsTrolley.castShadow = true
  stsTrolley.visible = false
  hero.add(stsTrolley)
  const AGV_PATH = [
    new THREE.Vector2(heroX, heroLaneZ),
    new THREE.Vector2(F_X0 - 12, heroLaneZ),
    new THREE.Vector2(F_X0 - 12, STS_LAND_Z),
    new THREE.Vector2(STS_X, STS_LAND_Z),
  ]
  const SEG_LEN = AGV_PATH.slice(1).map((p, i) => p.distanceTo(AGV_PATH[i]))
  const PATH_LEN = SEG_LEN.reduce((a, b) => a + b, 0)
  function pathAt(s: number): THREE.Vector2 {
    s = Math.max(0, Math.min(PATH_LEN, s))
    for (let i = 0; i < SEG_LEN.length; i++) {
      if (s <= SEG_LEN[i] || i === SEG_LEN.length - 1) return AGV_PATH[i].clone().lerp(AGV_PATH[i + 1], Math.min(1, s / SEG_LEN[i]))
      s -= SEG_LEN[i]
    }
    return AGV_PATH[AGV_PATH.length - 1].clone()
  }

  /* cảnh 7: vết đường đi của container, vẽ dần như nét mực trên sơ đồ */
  const TRAIL_PTS = [
    new THREE.Vector3(40, 1.2, Z0 + 11 * STRIP + 80),
    new THREE.Vector3(0, 1.2, Z0 + 11 * STRIP + 56),
    new THREE.Vector3(0, 1.2, heroLaneZ),
    new THREE.Vector3(heroX, 1.2, heroLaneZ),
    new THREE.Vector3(heroX, LIFT_TO + C.H / 2, heroLaneZ),
    new THREE.Vector3(heroX, LIFT_TO + C.H / 2, ROW2_Z),
    new THREE.Vector3(heroX, SLOT_Y + C.H / 2, ROW2_Z),
    new THREE.Vector3(heroX, LIFT_TO + C.H / 2 + 1, ROW2_Z),
    new THREE.Vector3(heroX, LIFT_TO + C.H / 2 + 1, heroLaneZ),
    new THREE.Vector3(heroX, 3, heroLaneZ),
    new THREE.Vector3(F_X0 - 12, 3, heroLaneZ),
    new THREE.Vector3(F_X0 - 12, 3, STS_LAND_Z),
    new THREE.Vector3(STS_X, 3, STS_LAND_Z),
    new THREE.Vector3(STS_X, 34 + C.H / 2, STS_LAND_Z),
    new THREE.Vector3(STS_X, 34 + C.H / 2, SHIP.z),
    new THREE.Vector3(STS_X, SHIP.y + C.H / 2, SHIP.z),
  ]
  const trailCurve = new THREE.CurvePath<THREE.Vector3>()
  for (let i = 0; i < TRAIL_PTS.length - 1; i++) trailCurve.add(new THREE.LineCurve3(TRAIL_PTS[i], TRAIL_PTS[i + 1]))
  const TRAIL_SEG = 1800
  const TRAIL_RAD = 6
  const trail = new THREE.Mesh(
    new THREE.TubeGeometry(trailCurve, TRAIL_SEG, 2.6, TRAIL_RAD, false),
    new THREE.MeshBasicMaterial({ color: '#111111' }),
  )
  trail.visible = false
  trail.frustumCulled = false
  hero.add(trail)
  const TRAIL_CUM = [0]
  for (let i = 1; i < TRAIL_PTS.length; i++) TRAIL_CUM.push(TRAIL_CUM[i - 1] + TRAIL_PTS[i].distanceTo(TRAIL_PTS[i - 1]))
  const fracAt = (i: number) => TRAIL_CUM[i] / TRAIL_CUM[TRAIL_CUM.length - 1]
  const NODE_IDX = [0, 6, 10, 15]
  const nodes = NODE_IDX.map((i) => {
    const m = new THREE.Mesh(new THREE.SphereGeometry(7, 20, 14), new THREE.MeshBasicMaterial({ color: '#9fdc8c' }))
    m.position.copy(TRAIL_PTS[i])
    m.visible = false
    hero.add(m)
    return m
  })
  /** Ẩn vệt và nút của cảnh 7 (nhãn DOM của nút thuộc 9.4). */
  function hideTrail(): void {
    trail.visible = false
    nodes.forEach((n) => {
      n.visible = false
    })
  }
  /** Ẩn mọi thứ của cảnh 6 và trả container về hướng ban đầu. */
  function hideScene6(): void {
    heroAgv.visible = stsSp.g.visible = stsRopes.g.visible = stsTrolley.visible = false
    boxPivot.rotation.y = 0
    hideTrail()
  }

  /** Vị trí nhãn F1–F12, H1–H12 (theo thứ tự đó). */
  const blockLabels: { name: string; p: THREE.Vector3 }[] = []
  for (const col of ['F', 'H'] as const)
    for (let i = 1; i <= 12; i++) {
      const o = blockO(col, i)
      blockLabels.push({ name: `${col}${i}`, p: new THREE.Vector3(col === 'F' ? o.x0 - 14 : o.x0 + BLOCK_LEN + 14, 2, o.z0 + 11) })
    }

  /** Tâm cảng (đích camera cuối cảnh 0). */
  const PORT_C = new THREE.Vector3(-10, 0, (QUAY_Z + Z0 + 12 * STRIP) / 2 - 10)

  return {
    world,
    hero,
    statics,
    M,
    DESAT,
    heroO,
    heroX,
    heroLaneZ,
    rtgCZ,
    RTG,
    ROW2_Z,
    SLOT_Y,
    TRUCK_DECK,
    LIFT_TO,
    hRTG,
    hTrolley,
    hTruck,
    box,
    boxPivot,
    sp,
    rs,
    slotMark,
    slotEdges,
    slotTop,
    holdMark,
    holdEdges,
    holdTop,
    voyage,
    setVoyage,
    shipA,
    shipB,
    SHIP,
    STS_X,
    STS_LAND_Z,
    BOOM_Y,
    AGV_Y,
    heroAgv,
    stsSp,
    stsRopes,
    stsTrolley,
    AGV_PATH,
    PATH_LEN,
    pathAt,
    TRAIL_PTS,
    TRAIL_SEG,
    TRAIL_RAD,
    TRAIL_CUM,
    fracAt,
    NODE_IDX,
    trail,
    nodes,
    hideTrail,
    hideScene6,
    blockLabels,
    PORT_C,
    /** Đích camera cảnh 7 (mockup `PORT_W`): giữa vệt đường đi theo trục x, từ cổng (x 40) tới
     *  điểm xa nhất về phía tây (góc block F hoặc STS QC17); với bãi 75 bay công thức cho -237
     *  (mockup viết -238, chênh 1 đơn vị do làm tròn). */
    PORT_W: new THREE.Vector3(Math.round((40 + Math.min(F_X0 - 12, STS_X)) / 2), 0, 5),
    GATE_LABEL: new THREE.Vector3(40, 14, Z0 + 11 * STRIP + 80),
    QUAY_LABEL: new THREE.Vector3(-60, 30, QUAY_Z + 10),
  }
}
