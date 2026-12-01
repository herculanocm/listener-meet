import { MeetingDetailContent, type MeetingDetailViewProps } from "./meeting/MeetingDetailContent";

// Fachada fina mantendo a assinatura exportada de MeetingDetailView (F6.3, lote 1F)
export function MeetingDetailView(props: MeetingDetailViewProps) {
  return <MeetingDetailContent {...props} />;
}
