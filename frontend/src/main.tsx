import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
// Pretendard 가변 글꼴(동적 서브셋, font-display: swap). 쓰는 글자의 조각 파일만 받는다.
import 'pretendard/dist/web/variable/pretendardvariable-dynamic-subset.css'
import './index.css'
import './app.css'
import App from './App.tsx'
import { pickClient } from './api/config'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App client={pickClient()} />
  </StrictMode>,
)
