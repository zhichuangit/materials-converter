import { Route, Routes } from 'react-router-dom'
import Layout from './components/Layout'
import Dashboard from './pages/Dashboard'
import Books from './pages/Books'
import BookDetail from './pages/BookDetail'
import System from './pages/System'
import Queue from './pages/Queue'
import Rules from './pages/Rules'

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<Dashboard />} />
        <Route path="/books" element={<Books />} />
        <Route path="/books/:id" element={<BookDetail />} />
        <Route path="/queue" element={<Queue />} />
        <Route path="/rules" element={<Rules />} />
        <Route path="/system" element={<System />} />
        <Route path="*" element={<div className="p-10 text-center text-ink-muted">页面不存在</div>} />
      </Route>
    </Routes>
  )
}