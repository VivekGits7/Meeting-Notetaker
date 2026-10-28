import { STATUS_LABEL, STATUS_TONE } from '@/meeting/labels';
import type { MeetingStatus } from '@/meeting/types';

export function MeetingStatusBadge({ status }: { status: MeetingStatus }) {
  return <span className="status-badge"><span className={`dot ${STATUS_TONE[status]}`} />{STATUS_LABEL[status]}</span>;
}
