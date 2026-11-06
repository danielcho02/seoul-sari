import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import 'pretendard/dist/web/variable/pretendardvariable-dynamic-subset.css'
import '../index.css'
import './credits.css'
import CreditsPage from './CreditsPage'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <CreditsPage />
  </StrictMode>,
)
