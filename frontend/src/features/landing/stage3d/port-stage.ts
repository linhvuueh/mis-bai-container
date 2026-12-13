import * as THREE from 'three'
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js'
import { GTAOPass } from 'three/addons/postprocessing/GTAOPass.js'
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js'
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js'

import { LANDING_WIDE_QUERY } from '../layout.ts'
import { matchesMedia } from '../stage-mode.ts'
import {
  aoRadius,
  cameraPose,
  clipInset,
  hudAlpha,
  lockChipState,
  mobileCardNow,
  scene0Fog,
  shadowSpan,
  spreaderState,
  type CameraTarget,
  type ClipInset,
  type LockChipState,
  type StageView,
} from './timeline.ts'
import { createHaUpdater, type HaHud } from './ha-update.ts'
import { haFog, type HaPose } from './timeline-ha.ts'
import { C, CANVAS_COLOR_HEX, createWorld, ropesTo, setLamp, type PortWorld } from './world.ts'

// Renderer 3D dùng chung của landing (story 9.3, 9.4): một WebGLRenderer (WebGL2), một EffectComposer
// (RenderPass → GTAO → OutputPass), một camera và cả thế giới dựng sẵn (world.ts). Chuyển từ mockup
// `.working/scene0/index.html` dòng 755–780 (renderer, ánh sáng), 1225–1265 (hậu kỳ, resize, HUD)
// và 1266–1345 (`update(q)` cảnh 0). Cảnh 4–7 (`renderHa`, story 9.4) nằm ở ha-update.ts, chạy trên
// cùng đối tượng này; `attachTo` chuyển canvas giữa pin cảnh 0 và pin cảnh 4–7 như mockup.
//
// Canvas do stage tự tạo (không nhận canvas của React): StrictMode gắn/gỡ hai lần, mỗi lần một
// canvas và một context mới, `dispose` trả context ngay.
//
// Khung ảo: canvas thật nằm dưới nav dính (`navOffset` px). Camera dựng hình cho cả khung nhìn như
// mockup rồi chỉ vẽ phần dưới nav (`setViewOffset`), nên vật thể và khung hiện đúng chỗ trên màn
// hình như mockup.

/** Phần tử HUD cảnh 0 (đều nằm trong lớp HUD cùng khung với canvas). */
export interface Scene0Hud {
  lock: HTMLElement
  id: HTMLElement
  quay: HTMLElement
  gate: HTMLElement
  /** 24 nhãn block, theo thứ tự BLOCK_NAMES. */
  blocks: HTMLElement[]
  /** Đổi chữ chip khóa (chỉ gọi khi trạng thái hay số góc đổi). */
  setLock(state: LockChipState, count: number): void
}

export interface Scene0Input {
  /** Số px đã cuộn kể từ lúc pin cảnh 0 bắt đầu dính (cuộn thật, không làm mượt). */
  scrolled: number
  /** Điện thoại: mép trên thẻ render lúc q = 0, tọa độ khung ảo (mobileCardTop). */
  cardTop: number
}

export interface PortStage {
  readonly canvas: HTMLCanvasElement
  readonly world: PortWorld
  readonly three: {
    scene: THREE.Scene
    camera: THREE.PerspectiveCamera
    renderer: THREE.WebGLRenderer
    composer: EffectComposer
    sun: THREE.DirectionalLight
    ao: GTAOPass | null
  }
  /** Khung hiện tại (sau `resize`). */
  readonly view: Readonly<StageView>
  /** Chuyển canvas vào đầu `parent` (9.4: pin cảnh 4–7). */
  attachTo(parent: HTMLElement): void
  /** Cỡ canvas (px CSS) và phần nav che đầu khung nhìn. */
  resize(width: number, height: number, navOffset: number): void
  setScene0Hud(hud: Scene0Hud | null): void
  /** Đặt cảnh theo q của cảnh 0; trả inset clip (tọa độ canvas) để áp cho canvas và HUD. */
  updateScene0(q: number, input: Scene0Input): ClipInset
  setHaHud(hud: HaHud | null): void
  /** Đặt cảnh 4–7 theo Q của khối (`renderHa` của mockup). */
  updateHa(Q: number): void
  /** Đặt một nhãn HUD vào điểm 3D `p` với độ hiện `alpha`. */
  place(el: HTMLElement, p: THREE.Vector3, alpha: number): void
  render(): void
  dispose(): void
}

const DEG = Math.PI / 180
const sph = (az: number, el: number, d: number) =>
  new THREE.Vector3(Math.sin(az * DEG) * Math.cos(el * DEG), Math.sin(el * DEG), Math.cos(az * DEG) * Math.cos(el * DEG)).multiplyScalar(d)

/** Dựng renderer và cả thế giới. Ném lỗi khi không tạo được context WebGL2 (bên gọi hiện bản
 *  dự phòng). */
export function createPortStage(): PortStage {
  const canvas = document.createElement('canvas')
  canvas.setAttribute('aria-hidden', 'true')
  canvas.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;display:block'
  const gl2 = canvas.getContext('webgl2', { antialias: false, powerPreference: 'high-performance' })
  if (!gl2) throw new Error('Không có WebGL2.')

  /* ---------- renderer, cảnh, ánh sáng ---------- */
  const renderer = new THREE.WebGLRenderer({ canvas, context: gl2, antialias: false, powerPreference: 'high-performance' })
  // Dựng phần còn lại lỗi (PMREM, thế giới, hậu kỳ) thì trả context ngay rồi ném tiếp.
  try {
    return buildPortStage(canvas, renderer)
  } catch (error) {
    renderer.dispose()
    renderer.forceContextLoss()
    throw error
  }
}

function buildPortStage(canvas: HTMLCanvasElement, renderer: THREE.WebGLRenderer): PortStage {
  const CANVAS_COLOR = new THREE.Color(CANVAS_COLOR_HEX)
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
  renderer.outputColorSpace = THREE.SRGBColorSpace
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = 1.0
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = THREE.PCFSoftShadowMap
  renderer.shadowMap.autoUpdate = false

  const scene = new THREE.Scene()
  scene.background = CANVAS_COLOR.clone()
  const fog = new THREE.Fog(CANVAS_COLOR.clone(), 40, 400)
  scene.fog = fog
  const pmrem = new THREE.PMREMGenerator(renderer)
  const room = new RoomEnvironment()
  const envTexture = pmrem.fromScene(room, 0.04).texture
  scene.environment = envTexture
  scene.environmentIntensity = 0.55

  const hemi = new THREE.HemisphereLight('#f7f5f0', '#b8b2a6', 0.75)
  scene.add(hemi)
  const sun = new THREE.DirectionalLight('#fff4e2', 2.6)
  sun.castShadow = true
  sun.shadow.mapSize.set(4096, 4096)
  const SUN_DIR = new THREE.Vector3(0.55, 0.78, 0.3).normalize()
  scene.add(sun)
  scene.add(sun.target)

  const camera = new THREE.PerspectiveCamera(28, 1, 0.1, 6000)

  const world = createWorld(scene)

  /* ---------- hậu kỳ ---------- */
  const composer = new EffectComposer(renderer)
  composer.addPass(new RenderPass(scene, camera))
  let ao: GTAOPass | null = null
  try {
    ao = new GTAOPass(scene, camera, 1, 1)
    ao.blendIntensity = 0.9
    ao.updateGtaoMaterial({ radius: 0.5, distanceExponent: 1.4, thickness: 1, scale: 1, samples: 16 })
    ao.updatePdMaterial({ radius: 6, rings: 2, samples: 16 })
    composer.addPass(ao)
  } catch (error) {
    console.warn('Tắt AO:', error)
    ao = null
  }
  composer.addPass(new OutputPass())

  /* ---------- khung ---------- */
  const view: StageView & { canvasH: number } = { w: 1, h: 1, canvasH: 1, mobile: false, navOffset: 0 }
  let sized = ''

  function resize(width: number, height: number, navOffset: number) {
    const w = Math.max(1, Math.round(width))
    const h = Math.max(1, Math.round(height))
    // Canvas chuyển giữa hai pin cùng cỡ: không cấp phát lại bộ đệm khi không có gì đổi.
    const key = [w, h, navOffset, window.devicePixelRatio, matchesMedia(window, LANDING_WIDE_QUERY)].join()
    if (key === sized) return
    sized = key
    view.w = w
    view.canvasH = h
    view.navOffset = Math.max(0, navOffset)
    view.h = h + view.navOffset
    // Cùng nguồn với bố cục CSS (mốc `landing` 900px), không theo bề rộng canvas (trừ thanh cuộn).
    view.mobile = !matchesMedia(window, LANDING_WIDE_QUERY)
    // Đọc lại mỗi lần đổi cỡ: phóng to trình duyệt hay chuyển màn hình đổi devicePixelRatio.
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    renderer.setSize(w, h, false)
    composer.setPixelRatio(renderer.getPixelRatio())
    composer.setSize(w, h)
    camera.aspect = w / view.h
  }

  /* ---------- HUD ---------- */
  let hud: Scene0Hud | null = null
  let lockShown = ''
  const v3 = new THREE.Vector3()
  function place(el: HTMLElement, p: THREE.Vector3, alpha: number) {
    if (alpha <= 0.01) {
      el.style.opacity = '0'
      return
    }
    v3.copy(p).project(camera)
    if (v3.z > 1) {
      el.style.opacity = '0'
      return
    }
    let x = (v3.x * 0.5 + 0.5) * view.w
    let y = (-v3.y * 0.5 + 0.5) * view.canvasH
    if (el.dataset.clamp !== undefined) {
      const label = el.firstElementChild as HTMLElement | null
      const hw = (label?.offsetWidth || 0) / 2 + 8
      x = Math.min(view.w - hw, Math.max(hw, x))
      // Nav của app nền đặc (mockup trong suốt): nhãn sát mép trên không bị nav che mất nửa.
      y = Math.max((label?.offsetHeight || 0) / 2 + 8, y)
    }
    el.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`
    el.style.opacity = alpha.toFixed(3)
  }

  /* ---------- camera, sương, nắng và bóng bám theo vùng nhìn ---------- */
  // Dùng chung cho cảnh 0 và 4–7: camera dựng hình cho cả khung ảo rồi chỉ vẽ phần dưới nav.
  function aim(
    tgt: THREE.Vector3,
    pose: { d: number; az: number; el: number; ox: number; oy: number },
    fogRange: { near: number; far: number },
  ) {
    const { d } = pose
    camera.position.copy(tgt).add(sph(pose.az, pose.el, d))
    camera.lookAt(tgt)
    camera.near = Math.max(0.05, d * 0.02)
    camera.far = d * 6 + 900
    camera.setViewOffset(view.w, view.h, -pose.ox * view.w, -pose.oy * view.h + view.navOffset, view.w, view.canvasH)
    camera.updateProjectionMatrix()
    camera.updateMatrixWorld()
    fog.near = fogRange.near
    fog.far = fogRange.far

    const span = shadowSpan(d)
    sun.target.position.copy(tgt)
    sun.position.copy(tgt).addScaledVector(SUN_DIR, span * 2)
    const sc = sun.shadow.camera
    sc.left = -span
    sc.right = span
    sc.top = span
    sc.bottom = -span
    sc.near = 0.5
    sc.far = span * 4.5
    sc.updateProjectionMatrix()
    sun.shadow.bias = -0.0003
    sun.shadow.normalBias = span * 0.0009
    renderer.shadowMap.needsUpdate = true
    if (ao) ao.updateGtaoMaterial({ radius: aoRadius(d) })
  }

  /* ---------- cảnh 4–7 ---------- */
  const ha = createHaUpdater({
    world,
    place,
    view,
    aim: (tgt: THREE.Vector3, pose: HaPose) => aim(tgt, pose, haFog(pose.d)),
    tokenColor(name, fallback) {
      const value = canvas.parentElement ? getComputedStyle(canvas.parentElement).getPropertyValue(name).trim() : ''
      const color = new THREE.Color(fallback)
      if (value) {
        try {
          color.setStyle(value)
        } catch {
          // Giá trị token lạ: giữ màu dự phòng (cùng giá trị bảng C).
        }
      }
      return color
    },
  })

  /* ---------- cập nhật cảnh 0 theo q ---------- */
  const T: Record<CameraTarget, THREE.Vector3> = {
    spreader: new THREE.Vector3(),
    box: new THREE.Vector3(),
    rtg: new THREE.Vector3(world.heroX, 8, world.rtgCZ),
    port: world.PORT_C,
  }
  const heroLabel = new THREE.Vector3()
  const lockLabel = new THREE.Vector3()

  function updateScene0(q: number, input: Scene0Input): ClipInset {
    const { heroX, heroLaneZ, rtgCZ, sp, rs } = world
    world.hTrolley.position.z = heroLaneZ - rtgCZ
    world.slotMark.visible = false
    world.holdMark.visible = false
    world.voyage.mesh.visible = false
    world.DESAT.value = 0
    world.hideScene6()
    world.hTruck.visible = true

    /* khung chụp hạ, khóa, nhấc */
    const s = spreaderState(q)
    world.boxPivot.position.set(heroX, s.boxY, heroLaneZ)
    const spY = s.boxY + C.H + s.hover
    sp.g.position.set(heroX, spY, heroLaneZ)
    sp.flags.forEach((f, k) => {
      f.rotation.y = (s.flags[k] * Math.PI) / 2
    })
    sp.lamps.forEach((m, k) => setLamp(m, s.lockedEach[k] ? 'locked' : s.landed ? 'landed' : 'idle'))
    sp.locks.forEach((l) => {
      l.visible = !s.landed
      l.rotation.y = 0
    })
    ropesTo(rs, heroX, heroLaneZ, world.RTG.TOP + 1.35, spY + 1.9)
    T.spreader.set(heroX, spY - 1.1, heroLaneZ)

    /* thẻ render ở nửa phải nở ra tràn màn khi bắt đầu cuộn */
    const cardNow = view.mobile ? mobileCardNow(input.cardTop, input.scrolled, q) : 0
    const clip = clipInset(q, view, cardNow)
    T.box.set(heroX, s.boxY + C.H * 0.6, heroLaneZ)

    /* camera */
    const pose = cameraPose(q, view, cardNow)
    const tgt = T[pose.from].clone().lerp(T[pose.to], pose.t)
    aim(tgt, pose, scene0Fog(q, pose.d))

    /* HUD */
    if (hud) {
      const state = lockChipState(s.locked, s.landed)
      const key = `${state}:${s.locked}`
      if (key !== lockShown) {
        lockShown = key
        hud.setLock(state, s.locked)
      }
      const alpha = hudAlpha(q, view.mobile)
      place(hud.lock, lockLabel.copy(T.spreader).add(new THREE.Vector3(0, 2.0, 0)), alpha.lock)
      heroLabel.set(heroX + 1.0, s.boxY + C.H * 0.6, heroLaneZ + C.W / 2 + 0.2)
      place(hud.id, heroLabel, alpha.id)
      hud.blocks.forEach((el, index) => {
        const label = world.blockLabels[index]
        if (label) place(el, label.p, alpha.blocks)
      })
      place(hud.quay, world.QUAY_LABEL, alpha.zones)
      place(hud.gate, world.GATE_LABEL, alpha.zones)
    }
    return clip
  }

  let disposed = false
  function dispose() {
    if (disposed) return
    disposed = true
    const geometries = new Set<THREE.BufferGeometry>()
    const materials = new Set<THREE.Material>()
    const textures = new Set<THREE.Texture>()
    scene.traverse((object) => {
      const mesh = object as THREE.Mesh
      if (mesh.geometry) geometries.add(mesh.geometry)
      if (mesh.material) for (const material of Array.isArray(mesh.material) ? mesh.material : [mesh.material]) materials.add(material)
      if ((object as THREE.InstancedMesh).isInstancedMesh) (object as THREE.InstancedMesh).dispose()
    })
    for (const material of materials) {
      for (const value of Object.values(material)) if (value instanceof THREE.Texture) textures.add(value)
      material.dispose()
    }
    textures.forEach((texture) => texture.dispose())
    geometries.forEach((geometry) => geometry.dispose())
    envTexture.dispose()
    room.dispose()
    pmrem.dispose()
    sun.shadow.dispose()
    for (const pass of composer.passes) pass.dispose()
    composer.dispose()
    renderer.dispose()
    renderer.forceContextLoss()
    canvas.remove()
    hud = null
    ha.setHud(null)
  }

  return {
    canvas,
    world,
    three: { scene, camera, renderer, composer, sun, ao },
    view,
    attachTo(parent) {
      if (canvas.parentElement !== parent) parent.prepend(canvas)
    },
    resize,
    setScene0Hud(next) {
      hud = next
      lockShown = ''
    },
    updateScene0,
    setHaHud: ha.setHud,
    updateHa: ha.update,
    place,
    render() {
      if (!disposed) composer.render()
    },
    dispose,
  }
}
