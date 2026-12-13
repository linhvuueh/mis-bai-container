import * as THREE from 'three'

import { ease, easeIO, lerp, LIFT_TO, seg } from './timeline.ts'
import {
  desat5,
  desat7,
  drawAt,
  haCameraPose,
  haScene,
  holdAlpha,
  holdState,
  nodeShown,
  slotAlpha,
  slotMeta,
  voyageRevealed,
  type HaPose,
  type HaTarget,
  type SlotMeta,
} from './timeline-ha.ts'
import { bayX, C, lampsTo, QUAY_Z, ROW, ROWS, ropesTo, setLamp, type PortWorld } from './world.ts'

// Cập nhật cảnh 4–7 trên thế giới dựng sẵn (story 9.4): chuyển gần nguyên `update4`–`update7` và
// `renderHa` của mockup `.working/scene0/index.html` dòng 1346–1607. Thẻ cảnh (cabin, điều kiện,
// kế hoạch, nhật ký) là React (ha-cards.tsx) đọc cùng Q; ở đây chỉ có vật thể 3D, camera và nhãn
// HUD gắn vào vật thể.
//
// Sửa lỗi mock: viền "bị giữ" và dấu ô vừa đặt lấy màu trạng thái từ token bảng C
// (`--c-status-blocked`, `--c-status-success` trong src/index.css) thay cho `#c0392b`, `#1f9d55`.

/** Nhãn HUD của pin cảnh 4–7 (`aria-hidden`). */
export interface HaHud {
  /** Thẻ ô F5-31-2-3 (cảnh 4). */
  slot: HTMLElement
  /** Chip "Bị giữ" / "Đủ điều kiện xếp" (cảnh 5). */
  hold: HTMLElement
  /** Bốn nhãn nút trên vết (cảnh 7): Cổng, F5-31-2-3, Ra cầu tàu, QC17. */
  nodes: HTMLElement[]
  setSlotMeta(state: SlotMeta): void
  setHold(state: 'held' | 'cleared'): void
}

export interface HaContext {
  world: PortWorld
  /** Đặt camera, sương, nắng/bóng và AO theo đích và tư thế. */
  aim(tgt: THREE.Vector3, pose: HaPose): void
  place(el: HTMLElement, p: THREE.Vector3, alpha: number): void
  readonly view: { mobile: boolean }
  /** Màu token CSS (đọc từ phần tử đang chứa canvas), có giá trị dự phòng. */
  tokenColor(name: string, fallback: string): THREE.Color
}

export function createHaUpdater(ctx: HaContext) {
  const { world: w, aim, place, view } = ctx
  const { heroX, heroLaneZ, rtgCZ, ROW2_Z, SLOT_Y, RTG, sp, rs, SHIP, STS_X, STS_LAND_Z, BOOM_Y, AGV_Y, PATH_LEN } = w

  const T: Record<HaTarget, THREE.Vector3> = {
    box: new THREE.Vector3(),
    slot: new THREE.Vector3(heroX, SLOT_Y + C.H, ROW2_Z),
    block: new THREE.Vector3(bayX(w.heroO, 31), 4, w.heroO.z0 + (ROWS * ROW) / 2),
    lane: new THREE.Vector3(heroX, 4, heroLaneZ),
    agv: new THREE.Vector3(),
    sts: new THREE.Vector3(STS_X, 18, QUAY_Z + 4),
    ship: new THREE.Vector3(SHIP.x, SHIP.y, SHIP.z),
    port: w.PORT_W,
  }
  const SLOT_LABEL = new THREE.Vector3(heroX + C.L / 2 + 0.4, SLOT_Y + C.H * 0.8, ROW2_Z + C.W / 2)
  const HOLD_LABEL = new THREE.Vector3(heroX, SLOT_Y + C.H + 0.4, ROW2_Z)
  const NODE_LABELS = w.NODE_IDX.map((i) => w.TRAIL_PTS[i].clone().add(new THREE.Vector3(0, 12, 0)))
  const tgt = new THREE.Vector3()

  let hud: HaHud | null = null
  let shownMeta: SlotMeta | null = null
  let shownHold: 'held' | 'cleared' | null = null

  /* màu trạng thái từ token, đọc một lần khi canvas đã nằm trong trang */
  let colors: { blocked: THREE.Color; success: THREE.Color } | null = null
  const statusColors = () => {
    if (!colors) {
      colors = {
        blocked: ctx.tokenColor('--c-status-blocked', '#9b2a1e'),
        success: ctx.tokenColor('--c-status-success', '#245c39'),
      }
      w.slotEdges.material.color.copy(colors.success)
      w.slotTop.material.color.copy(colors.success)
    }
    return colors
  }

  function shoot(scene: 4 | 5 | 6 | 7, q: number) {
    const pose = haCameraPose(scene, q, view.mobile)
    tgt.copy(T[pose.from]).lerp(T[pose.to], pose.t)
    aim(tgt, pose)
  }

  function hideNodes() {
    if (hud) for (const el of hud.nodes) place(el, NODE_LABELS[0], 0)
  }

  function setMeta(state: SlotMeta) {
    if (hud && state !== shownMeta) {
      shownMeta = state
      hud.setSlotMeta(state)
    }
  }

  /* ---------- cảnh 4: hạ bãi ---------- */
  function update4(q: number) {
    statusColors() // dấu ô đích nhận màu token trước lần vẽ đầu
    w.holdMark.visible = false
    w.voyage.mesh.visible = false
    if (hud) place(hud.hold, T.slot, 0)
    w.DESAT.value = 0
    w.hideScene6()
    hideNodes()
    w.hTruck.visible = true
    /* xe con chạy từ làn sang row 2, hạ xuống tier 3, mở khóa, khung chụp nâng lên */
    const travel = easeIO(seg(q, 0.12, 0.42))
    const lower = easeIO(seg(q, 0.42, 0.62))
    const z = lerp(heroLaneZ, ROW2_Z, travel)
    const boxY = lerp(LIFT_TO, SLOT_Y, lower)
    w.boxPivot.position.set(heroX, boxY, z)
    w.hTrolley.position.z = z - rtgCZ
    const unlock = (k: number) => seg(q, 0.63 + k * 0.022, 0.645 + k * 0.022)
    sp.flags.forEach((f, k) => {
      f.rotation.y = ((1 - ease(unlock(k))) * Math.PI) / 2
    })
    const rise = 3.4 * ease(seg(q, 0.73, 0.9))
    const spY = boxY + C.H + rise
    sp.g.position.set(heroX, spY, z)
    sp.lamps.forEach((m, k) => setLamp(m, unlock(k) < 1 ? 'locked' : rise < 0.05 ? 'landed' : 'idle'))
    sp.locks.forEach((l) => {
      l.visible = rise > 0.05
    })
    ropesTo(rs, heroX, z, RTG.TOP + 1.35, spY + 1.9)
    const mk = ease(seg(q, 0.8, 0.9))
    w.slotMark.visible = mk > 0
    w.slotEdges.material.opacity = mk
    w.slotTop.material.opacity = mk * 0.45
    T.box.set(heroX, boxY + C.H * 0.5, z)

    shoot(4, q)

    /* HUD */
    setMeta(slotMeta(q))
    if (hud) place(hud.slot, SLOT_LABEL, slotAlpha(q, view.mobile))
  }

  /* ---------- cảnh 5: bị giữ ---------- */
  function update5(q: number) {
    /* container đã nằm ở F5-31-2-3, khung chụp đã nâng (đúng trạng thái cuối cảnh 4) */
    w.hideScene6()
    hideNodes()
    w.hTruck.visible = false
    w.boxPivot.position.set(heroX, SLOT_Y, ROW2_Z)
    w.hTrolley.position.z = ROW2_Z - rtgCZ
    sp.flags.forEach((f) => {
      f.rotation.y = 0
    })
    const spY = SLOT_Y + C.H + 3.4
    sp.g.position.set(heroX, spY, ROW2_Z)
    lampsTo(sp.lamps, 'idle')
    sp.locks.forEach((l) => {
      l.visible = true
    })
    ropesTo(rs, heroX, ROW2_Z, RTG.TOP + 1.35, spY + 1.9)
    const fadeSlot = 1 - ease(seg(q, 0, 0.1))
    w.slotMark.visible = fadeSlot > 0
    w.slotEdges.material.opacity = fadeSlot
    w.slotTop.material.opacity = fadeSlot * 0.45

    /* kiểm cả chuyến: 41 container cùng chuyến sáng dần, container nhân vật bị giữ rồi được gỡ */
    w.DESAT.value = desat5(q)
    w.setVoyage(voyageRevealed(q, w.voyage.pick.length))
    const state = holdState(q)
    const held = state !== 'checking'
    const cleared = state === 'cleared'
    const hk = holdAlpha(q)
    w.holdMark.visible = held
    const { blocked, success } = statusColors()
    w.holdEdges.material.color.copy(cleared ? success : blocked)
    w.holdTop.material.color.copy(cleared ? success : blocked)
    w.holdEdges.material.opacity = hk
    w.holdTop.material.opacity = hk * (cleared ? 0.62 : 0.55)

    shoot(5, q)

    /* HUD */
    if (hud) {
      place(hud.slot, T.slot, 0)
      const chip = cleared ? 'cleared' : 'held'
      if (chip !== shownHold) {
        shownHold = chip
        hud.setHold(chip)
      }
      place(hud.hold, HOLD_LABEL, held ? hk : 0)
    }
  }

  /* ---------- cảnh 6: xếp tàu ---------- */
  function update6(q: number) {
    w.holdMark.visible = false
    w.voyage.mesh.visible = false
    w.slotMark.visible = false
    w.DESAT.value = 0
    w.hTruck.visible = false
    w.hideTrail()
    hideNodes()
    if (hud) {
      place(hud.slot, T.slot, 0)
      place(hud.hold, T.slot, 0)
    }
    w.heroAgv.visible = w.stsSp.g.visible = w.stsRopes.g.visible = w.stsTrolley.visible = true

    /* A. RTG nhấc khỏi F5-31-2-3, chạy sang làn, đặt lên xe chở */
    const down = ease(seg(q, 0.16, 0.2))
    const lockT = seg(q, 0.2, 0.22)
    const lift = easeIO(seg(q, 0.22, 0.27))
    const trav = easeIO(seg(q, 0.27, 0.31))
    const lower = easeIO(seg(q, 0.31, 0.345))
    const unlockT = seg(q, 0.345, 0.36)
    const rise = ease(seg(q, 0.36, 0.39))
    const rtgZ = lerp(ROW2_Z, heroLaneZ, trav)
    const yA = lower > 0 ? lerp(LIFT_TO, AGV_Y, lower) : lerp(SLOT_Y, LIFT_TO, lift)
    w.hTrolley.position.z = rtgZ - rtgCZ
    let rtgSpY: number
    if (q < 0.22) rtgSpY = SLOT_Y + C.H + 3.4 * (1 - down)
    else if (q < 0.345) rtgSpY = yA + C.H
    else rtgSpY = AGV_Y + C.H + 3.4 * rise
    sp.g.position.set(heroX, rtgSpY, rtgZ)
    sp.flags.forEach((f) => {
      f.rotation.y = ((q < 0.3 ? lockT : 1 - unlockT) * Math.PI) / 2
    })
    const rtgLocked = q >= 0.22 && q < 0.36
    const rtgLanded = (down >= 1 && q < 0.22) || (q >= 0.345 && rise < 0.05)
    lampsTo(sp.lamps, rtgLocked ? 'locked' : rtgLanded ? 'landed' : 'idle')
    sp.locks.forEach((l) => {
      l.visible = !(rtgLocked || rtgLanded)
    })
    ropesTo(rs, heroX, rtgZ, RTG.TOP + 1.35, rtgSpY + 1.9)

    /* B. xe chở chạy ra cầu tàu theo đường biên bãi */
    const drive = easeIO(seg(q, 0.4, 0.68))
    const s = drive * PATH_LEN
    const p = w.pathAt(s)
    const pa = w.pathAt(Math.min(PATH_LEN, s + 6))
    let yaw = Math.PI
    if (pa.distanceTo(p) > 0.01) yaw = Math.atan2(-(pa.y - p.y), pa.x - p.x)
    else if (s > 1) yaw = 0
    /* đầu kéo đi trước, container giữ đúng điểm trên đường */
    w.heroAgv.position.set(p.x + 0.3 * Math.cos(yaw), 0, p.y - 0.3 * Math.sin(yaw))
    w.heroAgv.rotation.y = yaw
    T.agv.set(p.x, 3, p.y)

    /* C. STS nhấc khỏi xe chở, chạy ra phía biển, hạ xuống tàu */
    const sDown = ease(seg(q, 0.68, 0.71))
    const sLock = seg(q, 0.71, 0.725)
    const sLift = easeIO(seg(q, 0.725, 0.78))
    const sTrav = easeIO(seg(q, 0.78, 0.86))
    const sLower = easeIO(seg(q, 0.86, 0.93))
    const sUnlock = seg(q, 0.93, 0.95)
    const sRise = ease(seg(q, 0.95, 1))
    const stsZ = lerp(STS_LAND_Z, SHIP.z, sTrav)
    const CLEAR = 34
    let bx = heroX
    let by = yA
    let bz = rtgZ
    let rot = 0
    if (q >= 0.345) {
      bx = p.x
      by = AGV_Y
      bz = p.y
      rot = yaw - Math.PI
    }
    if (q >= 0.725) {
      bx = STS_X
      bz = stsZ
      by = sLower > 0 ? lerp(CLEAR, SHIP.y, sLower) : lerp(AGV_Y, CLEAR, sLift)
      rot = -Math.PI
    }
    w.boxPivot.position.set(bx, by, bz)
    w.boxPivot.rotation.y = rot
    T.box.set(bx, Math.min(by, LIFT_TO) + C.H * 0.5, bz)
    let stsSpY: number
    if (q < 0.71) stsSpY = lerp(CLEAR + C.H + 2, AGV_Y + C.H, sDown)
    else if (q < 0.93) stsSpY = by + C.H
    else stsSpY = SHIP.y + C.H + 8 * sRise
    w.stsSp.g.position.set(STS_X, stsSpY, stsZ)
    w.stsSp.flags.forEach((f) => {
      f.rotation.y = ((q < 0.8 ? sLock : 1 - sUnlock) * Math.PI) / 2
    })
    const sLocked = q >= 0.725 && q < 0.95
    const sLanded = (sDown >= 1 && q < 0.725) || (q >= 0.93 && sRise < 0.05)
    lampsTo(w.stsSp.lamps, sLocked ? 'locked' : sLanded ? 'landed' : 'idle')
    w.stsSp.locks.forEach((l) => {
      l.visible = !(sLocked || sLanded)
    })
    w.stsTrolley.position.set(STS_X, BOOM_Y + 1.1, stsZ)
    ropesTo(w.stsRopes, STS_X, stsZ, BOOM_Y, stsSpY + 1.9)

    shoot(6, q)
  }

  /* ---------- cảnh 7: vết ---------- */
  const F3 = w.fracAt(3)
  const F6 = w.fracAt(6)
  const F9 = w.fracAt(9)
  const NODE_FRAC = w.NODE_IDX.map((i) => w.fracAt(i))
  function update7(q: number) {
    update6(1) /* mọi vật thể ở trạng thái cuối cảnh 6: container đã nằm trên tàu */
    w.DESAT.value = desat7(q)
    const f = drawAt(q, F3, F6, F9)
    w.trail.visible = f > 0
    w.trail.geometry.setDrawRange(0, Math.floor(f * w.TRAIL_SEG) * w.TRAIL_RAD * 6)
    w.nodes.forEach((n, i) => {
      n.visible = nodeShown(q, f, NODE_FRAC[i])
    })

    shoot(7, q)

    if (hud) hud.nodes.forEach((el, i) => place(el, NODE_LABELS[i], w.nodes[i].visible ? 1 : 0))
  }

  return {
    setHud(next: HaHud | null) {
      hud = next
      shownMeta = null
      shownHold = null
    },
    /** `renderHa(Q)` của mockup: cảnh = phần tư của Q. */
    update(Q: number) {
      const { scene, q } = haScene(Q)
      if (scene === 4) update4(q)
      else if (scene === 5) update5(q)
      else if (scene === 6) update6(q)
      else update7(q)
    },
  }
}
