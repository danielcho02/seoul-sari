import ApartmentCoordinateSources from '../components/ApartmentCoordinateSources'
import { creditGroups, SLOTS, workTitle, type MediaCredit, type Slots } from './credits'

const HOME = import.meta.env.BASE_URL

// 저작자 · 라이선스(링크) · 작품 제목(원본으로 가는 링크) · 손질 내역.
export function Credit({ credit: c }: { credit: MediaCredit }) {
  return (
    <>
      {c.author} ·{' '}
      {c.license_url ? (
        <a href={c.license_url} target="_blank" rel="noopener noreferrer">
          {c.license} <span className="sr-only">(새 탭에서 열림)</span>
        </a>
      ) : (
        c.license
      )}{' '}
      ·{' '}
      {c.source_page ? (
        <a href={c.source_page} target="_blank" rel="noopener noreferrer">
          {workTitle(c)} <span className="sr-only">(새 탭에서 열림)</span>
        </a>
      ) : (
        workTitle(c)
      )}
      {c.edited && <> · {c.edited}</>}
    </>
  )
}

// 사진 출처 페이지(credits.html). credits.json에서 받은 사진만 구마다 그린다(목록을 손으로 쓰지 않는다).
export default function CreditsPage({ slots = SLOTS }: { slots?: Slots }) {
  return (
    <main className="credits-page">
      <a className="credits-back" href={HOME}>
        <span aria-hidden="true">←</span> 서울살이로 돌아가기
      </a>
      <h1>사진·아파트 좌표 출처</h1>
      {creditGroups(slots).map((g) => (
        <section key={g.sgg5} aria-labelledby={`gu-${g.sgg5}`}>
          <h2 id={`gu-${g.sgg5}`}>{g.name}</h2>
          <ul className="credit-list">
            {g.items.map(({ slot, credit, thumb }) => (
              <li key={slot} className="credit-item" data-slot={slot}>
                <img src={thumb} width={240} height={150} alt="" loading="lazy" decoding="async" />
                <div>
                  <p className="credit-name">{credit.label}</p>
                  <p className="credit-line">
                    <Credit credit={credit} />
                  </p>
                  {credit.checked_at && <p className="credit-line">확인 {credit.checked_at}</p>}
                </div>
              </li>
            ))}
          </ul>
        </section>
      ))}
      <section aria-labelledby="apartment-coordinates">
        <h2 id="apartment-coordinates">아파트 좌표 출처</h2>
        <ApartmentCoordinateSources />
      </section>
    </main>
  )
}
