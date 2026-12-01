import { MeetingDetailContent, type MeetingDetailViewProps } from "./meeting/MeetingDetailContent";

// Fachada fina mantendo a assinatura exportada de MeetingDetailView (F6.3, lote 1F). A `key` por reunião remonta o
// conteúdo ao trocar de reunião: o seek, o modo da transcrição e o chat de uma não vazam para a outra (0.22.1).
export function MeetingDetailView(props: MeetingDetailViewProps) {
  return <MeetingDetailContent key={props.meetingId} {...props} />;
}
