import { describe, expect, it } from 'vitest'
import { photoIndex } from './photoIndex'

describe('photoIndex', () => {
  it('keeps only downloaded gu and dong slots, sorted, as file codes', () => {
    expect(
      photoIndex({
        'gu/1162': { downloaded: true, sgg_cd5: '11620' },
        'gu/1111': { downloaded: true }, // sgg_cd5가 없으면 0을 붙인다
        'gu/1153': { downloaded: false },
        'dong/1162058500': { downloaded: true },
        'dong/1162059500': { downloaded: false },
        'video/seoul-loop': { downloaded: true },
      }),
    ).toEqual({ gu: ['11110', '11620'], dong: ['1162058500'] })
  })
})
