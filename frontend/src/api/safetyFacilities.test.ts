import { expect, it, vi } from 'vitest'
import { createHttpClient } from './httpClient'
import { mockClient } from './mockClient'

const code = '1162059500'
const point = { lat: 37.48, lng: 126.95 }
const reply = (data: unknown) => Response.json({ success: true, data, error: null, meta: null })

it.each([[[], []], [null, null], [[point], null], [[], [point]]])('존재·0·미확인을 그대로 받는다', async (cctv, bell) => {
  const data = { adm_cd10: code, cctv, bell }
  const fetch = vi.fn(async () => reply(data))
  expect(await createHttpClient({ fetch }).getSafetyFacilities(code)).toEqual({ ok: true, data })
  expect(fetch).toHaveBeenCalledWith('/v1/dongs/1162059500/safety-facilities', expect.objectContaining({ method: 'GET', credentials: 'omit' }))
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(fetch).not.toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ body: expect.anything() }))
})

it.each([
  { adm_cd10: '1162057500', cctv: [], bell: [] },
  { adm_cd10: code, cctv: [{ lat: 92, lng: 127 }], bell: [] },
  { adm_cd10: code, cctv: [] },
])('다른 동 또는 잘못된 시설 응답을 거부한다', async (data) => {
  const api = createHttpClient({ fetch: async () => reply(data) })
  expect(await api.getSafetyFacilities(code)).toMatchObject({ ok: false, error: { code: 'BAD_RESPONSE' } })
})

it('취소 신호와 목업의 미등록 동을 처리한다', async () => {
  await expect(mockClient.getSafetyFacilities(code, AbortSignal.abort())).rejects.toMatchObject({ name: 'AbortError' })
  expect(await mockClient.getSafetyFacilities('1100000000')).toMatchObject({ ok: false, error: { status: 422 } })
  expect(await mockClient.getSafetyFacilities(code)).toMatchObject({ ok: true, data: { adm_cd10: code, bell: [] } })
})
