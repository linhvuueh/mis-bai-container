import { useQuery } from '@tanstack/react-query'

import { getContainer, listContainers, listVesselVisits, type ContainerLookupOut, type ContainerPageOut } from '@/client'
import { toContainerQuery, type ContainerSearch } from '@/features/containers/search'
import { VESSEL_VISIT_LIST_LIMIT, vesselVisitKeys } from '@/features/vessel-visits/queries'
import { visitCode } from '@/features/vessel-visits/rules'
import { unwrap } from '@/lib/api'
import { usePolledQuery, type PolledQuery } from '@/lib/polled-query'

// Dữ liệu của D7 · Container: GET /api/containers (danh sách) và GET /api/containers/{number}
// (trang một số) qua client sinh, poll 3 giây qua `usePolledQuery` (src/lib/polled-query.ts).
// Lựa chọn của chip "Chuyến" đọc từ GET /api/vessel-visits (story 2.3A), không poll.

export const containerKeys = {
  all: ['containers'] as const,
  list: (search: ContainerSearch) => ['containers', 'list', toContainerQuery(search)] as const,
  lookup: (number: string) => ['containers', 'lookup', number] as const,
}

export function useContainerList(search: ContainerSearch): PolledQuery<ContainerPageOut> {
  const query = toContainerQuery(search)
  return usePolledQuery({
    queryKey: containerKeys.list(search),
    queryFn: (request) => unwrap(listContainers({ query, ...request })),
  })
}

/** Mọi lượt của số container `number` (đã chuẩn hóa, đúng chữ số kiểm tra). */
export function useContainerLookup(number: string, enabled: boolean): PolledQuery<ContainerLookupOut> {
  return usePolledQuery({
    queryKey: containerKeys.lookup(number),
    queryFn: (request) => unwrap(getContainer({ path: { number }, ...request })),
    enabled,
  })
}

export interface VesselOption {
  id: number
  /** `TÊN TÀU / SỐ CHUYẾN`. */
  label: string
}

/** Chuyến cho chip lọc: một trang tối đa 200 chuyến (MAX_LIMIT của API), theo ETA. */
export function useVesselOptions() {
  return useQuery({
    queryKey: [...vesselVisitKeys.all, 'options'] as const,
    queryFn: async (): Promise<VesselOption[]> => {
      const page = await unwrap(listVesselVisits({ query: { limit: VESSEL_VISIT_LIST_LIMIT } }))
      return page.items.map((visit) => ({ id: visit.id, label: visitCode(visit) }))
    },
    retry: false,
    refetchOnWindowFocus: false,
  })
}
