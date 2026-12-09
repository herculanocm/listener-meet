export type MeetingSseEffect = "deleted" | "changed" | "ignore";

// Classifica `meetings.changed` por reunião para evitar GETs em janelas de outras reuniões e em reuniões excluídas (F6.15)
export function classifyMeetingsChanged(meetingId: number, data: Record<string, unknown>): MeetingSseEffect {
  if (data.deleted_id != null) {
    return Number(data.deleted_id) === meetingId ? "deleted" : "ignore";
  }
  if (Array.isArray(data.deleted_ids)) {
    return data.deleted_ids.some((id) => Number(id) === meetingId) ? "deleted" : "ignore";
  }
  if (Array.isArray(data.meeting_ids)) {
    return data.meeting_ids.some((id) => Number(id) === meetingId) ? "changed" : "ignore";
  }
  if (data.meeting_id != null) {
    return Number(data.meeting_id) === meetingId ? "changed" : "ignore";
  }
  return "changed";
}

export function isSeriesEventRelevant(meetingId: number, data: Record<string, unknown>): boolean {
  if (Array.isArray(data.meeting_ids)) return data.meeting_ids.some((id) => Number(id) === meetingId);
  if (data.meeting_id != null) return Number(data.meeting_id) === meetingId;
  return true;
}
