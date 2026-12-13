import { Component, type ErrorInfo, type ReactNode } from 'react'

// Chặn lỗi của sân khấu 3D (story 9.3, 9.4): tải chunk `three` lỗi hay component 3D ném lỗi khi
// render thì hiện bản dự phòng tĩnh, `console.warn` và báo `onError` (landing hiện ảnh tĩnh ở cả hai
// pin), không ném lên route. Landing vẫn đọc được đầy đủ.

interface StageBoundaryProps {
  fallback: ReactNode
  onError?: (error: unknown) => void
  children: ReactNode
}

export class StageBoundary extends Component<StageBoundaryProps, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    console.warn('Sân khấu 3D lỗi, dùng bản tĩnh:', error, info.componentStack)
    this.props.onError?.(error)
  }

  render() {
    return this.state.failed ? this.props.fallback : this.props.children
  }
}
