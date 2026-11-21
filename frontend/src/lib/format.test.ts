import { describe, expect, it } from 'vitest'
import { budgetPercent, SCORE_FILLS, scoreStep, scoreSteps, stepLabel } from './format'
import { LINE_STYLES } from './lines'

const hue = (hex: string) => {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
  const max = Math.max(r, g, b)
  const d = max - Math.min(r, g, b)
  const h = !d ? 0 : max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4
  return (h * 60 + 360) % 360
}
const apart = (a: number, b: number) => Math.min(Math.abs(a - b), 360 - Math.abs(a - b))

// 결정 D5: 점수 색은 청록(강조색)·노선색이 아닌 한 색조. 노선이 점수 면 위를 지나므로 색조가 겹치면 노선이 묻힌다(santa: 파랑이 1호선과 같은 색조였다).
describe('score fill hue', () => {
  it('stays at least 25° away from every subway line colour and the teal accents', () => {
    // SCORE_FILLS는 카카오 지도 색이자 index.css 밝은 화면 --scale-0..2와 같은 값이다(테스트 환경은 CSS 파일 내용을 비워 읽어 어두운 화면 값은 커밋 때 같은 식으로 잰다).
    const avoid = [...Object.values(LINE_STYLES).map((l) => l.color), '#2dd4bf', '#0f766e']
    for (const fill of SCORE_FILLS) for (const c of avoid) expect(apart(hue(fill), hue(c)), `${fill} vs ${c}`).toBeGreaterThanOrEqual(25)
  })
})

// 브라우저 QA U2(결정 D5): 점수를 그 검색 결과 안에서 3단계로 나눈다. 절대 구간(floor(score/20))은 결과 10곳이 70~83점에 몰려 3단계만 썼다.
describe('score steps within one search', () => {
  it('splits ten results into thirds and reports the range of each third', () => {
    const scores = [70.2, 71, 72.5, 74, 75, 76.4, 78, 80, 81.5, 83]
    const steps = scoreSteps(scores)
    expect(scores.map((s) => scoreStep(s, steps))).toEqual([0, 0, 0, 1, 1, 1, 2, 2, 2, 2])
    expect(steps.ranges).toEqual([
      [70.2, 72.5],
      [74, 76.4],
      [78, 83],
    ])
  })

  it('does not depend on the order the scores arrive in', () => {
    const steps = scoreSteps([83, 70.2, 78, 72.5, 74, 81.5, 71, 76.4, 75, 80])
    expect(steps.ranges[0]).toEqual([70.2, 72.5])
  })

  it('puts equal scores in one step (the top one)', () => {
    const steps = scoreSteps([80, 80, 80, 80])
    expect(scoreStep(80, steps)).toBe(2)
    expect(steps.ranges).toEqual([null, null, [80, 80]])
  })

  it('uses the top step for a single result and keeps two results apart', () => {
    expect(scoreStep(60, scoreSteps([60]))).toBe(2)
    const two = scoreSteps([60, 90])
    expect([scoreStep(60, two), scoreStep(90, two)]).toEqual([1, 2])
  })

  it('has no ranges without results', () => {
    expect(scoreSteps([]).ranges).toEqual([null, null, null])
  })

  it('labels a range in whole points, once when both ends round alike', () => {
    expect(stepLabel([70.2, 72.5])).toBe('70–73')
    expect(stepLabel([80, 80.4])).toBe('80')
  })
})

// 예산 안 비율은 이유 문장(파이썬 round(share * 100))과 같은 정수여야 한다. 파이썬은 .5를 짝수 쪽으로, Math.round는 위로 올린다.
describe('budgetPercent', () => {
  it.each([
    [0.46, 46],
    [0.285, 28], // 28.499999999999996
    [0.575, 57], // 57.49999999999999
    [0.425, 42], // 42.5 → 짝수
    [0.435, 44], // 43.5 → 짝수
    [0.125, 12],
    [0.625, 62],
    [0.005, 0],
    [0.015, 2],
    [0.995, 100], // 99.5 → 짝수 100
    [0, 0],
    [1, 100],
  ])('rounds a share of %s to %s like Python', (share, percent) => {
    expect(budgetPercent(share)).toBe(percent)
  })
})
