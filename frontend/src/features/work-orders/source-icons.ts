import { Cpu, LifeBuoy, Pen, type LucideIcon } from 'lucide-react'

import type { SourceChip } from '@/features/work-orders/queue'

/** Icon của chip nguồn ô đích (EXPERIENCE.md "Chip nguồn": mỗi nguồn một icon): Thủ công (bút), MIP
 *  (cpu), Dự phòng (phao). Dùng chung cho D5 (queue-screen.tsx) và thẻ lệnh cabin (order-card.tsx). */
export const SOURCE_ICONS: Record<SourceChip['icon'], LucideIcon> = { pen: Pen, mip: Cpu, fallback: LifeBuoy }
