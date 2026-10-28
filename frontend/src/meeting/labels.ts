import type { EmailStatus, Meeting, MeetingStatus } from '@/meeting/types';

export type StatusTone = 'live' | 'scheduled' | 'working' | 'done' | 'failed';

export const STATUS_LABEL: Record<MeetingStatus, string> = {
  scheduled: 'Scheduled',
  joining: 'Joining',
  in_progress: 'Live',
  processing: 'Writing minutes',
  completed: 'Minutes ready',
  failed: 'Failed',
};

export const STATUS_TONE: Record<MeetingStatus, StatusTone> = {
  scheduled: 'scheduled',
  joining: 'live',
  in_progress: 'live',
  processing: 'working',
  completed: 'done',
  failed: 'failed',
};

export const EMAIL_LABEL: Record<EmailStatus, string> = {
  pending: 'Sends after the meeting',
  sent: 'Sent',
  sent_to_fallback: 'No TCG recipient, kept in the notetaker mailbox',
  failed: 'Could not be sent',
  skipped: 'Not sent',
};

const BOT_LABEL: Record<string, string> = {
  ready: 'Getting ready',
  scheduled: 'Booked to join',
  staged: 'About to join',
  joining: 'Joining the call',
  waiting_room: 'Waiting in the lobby',
  joined_not_recording: 'In the call',
  joined_recording: 'In the call, recording',
  joined_recording_paused: 'Recording paused',
  joined_recording_permission_denied: 'Not allowed to record',
  leaving: 'Leaving the call',
  post_processing: 'Saving the recording',
  ended: 'Left the call',
  fatal_error: 'Could not join',
  data_deleted: 'Recording erased',
};

export function botLabel(state: string | null) {
  if (!state) return 'Not booked';
  return BOT_LABEL[state] ?? state.replace(/_/g, ' ');
}

export function platformLabel(platform: Meeting['platform']) {
  return platform === 'google_meet' ? 'Google Meet' : 'Microsoft Teams';
}

export function meetingTime(meeting: Meeting) {
  return meeting.join_at ?? meeting.created_at;
}

const dayFormat = new Intl.DateTimeFormat(undefined, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
const timeFormat = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });

export function formatDay(value: string) {
  return dayFormat.format(new Date(value));
}

export function formatTime(value: string) {
  return timeFormat.format(new Date(value));
}

const monthDay = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' });
const monthDayYear = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
const NEAR_DAYS: Record<number, string> = { [-1]: 'Yesterday', 0: 'Today', 1: 'Tomorrow' };

const weekdayDate = new Intl.DateTimeFormat(undefined, { weekday: 'short', month: 'short', day: 'numeric' });

export function formatShortDay(value: string) {
  const date = new Date(value);
  return date.getFullYear() === new Date().getFullYear() ? weekdayDate.format(date) : dayFormat.format(date);
}

export function formatWhen(value: string) {
  return `${formatShortDay(value)}, ${formatTime(value)}`;
}

export function shortWhen(value: string) {
  const date = new Date(value);
  const today = new Date();
  const days = Math.round((new Date(date).setHours(0, 0, 0, 0) - new Date(today).setHours(0, 0, 0, 0)) / 86400000);
  if (NEAR_DAYS[days]) return `${NEAR_DAYS[days]}, ${timeFormat.format(date)}`;
  if (date.getFullYear() === today.getFullYear()) return `${monthDay.format(date)}, ${timeFormat.format(date)}`;
  return monthDayYear.format(date);
}

const DELETABLE_BOT_STATES = new Set(['scheduled', 'ended', 'fatal_error', 'data_deleted']);
const FINISHED_BOT_STATES = new Set(['ended', 'fatal_error', 'data_deleted']);

export function canDeleteMeeting(meeting: Meeting) {
  return meeting.status !== 'processing' && (!meeting.bot_id || DELETABLE_BOT_STATES.has(meeting.bot_state || 'scheduled'));
}

export function deleteMessage(meeting: Meeting) {
  if (meeting.bot_id && FINISHED_BOT_STATES.has(meeting.bot_state || '')) {
    return 'The meeting, its transcript and minutes are wiped from the notetaker, and the bot recording and transcript are erased from the bot service. This cannot be undone.';
  }
  if (meeting.bot_id) return 'The booked bot is deleted from the bot service and this meeting is wiped from the notetaker. This cannot be undone.';
  return 'This meeting is wiped from the notetaker. No bot was booked for it. This cannot be undone.';
}

const FRIENDLY_ERRORS: Record<string, string> = {
  'The notetaker is already added to this meeting': 'Not booked, the notetaker already has a booking for this meeting link on that day',
  'Teams calendar invitation was cancelled or removed': 'The invite was cancelled or the notetaker was removed from it',
  'Rescheduling the Teams calendar bot': 'The invite moved, the bot is being booked again',
  'Could not schedule the calendar bot': 'The bot could not be booked',
};

export function friendlyError(message: string | null) {
  if (!message) return 'This meeting was not recorded';
  return FRIENDLY_ERRORS[message] ?? message;
}

export function formatSpan(ms: number) {
  const total = Math.max(0, Math.floor(ms / 1000));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (days) return `${days}d ${hours}h ${minutes}m`;
  if (hours) return `${hours}h ${minutes}m ${String(seconds).padStart(2, '0')}s`;
  if (minutes) return `${minutes}m ${String(seconds).padStart(2, '0')}s`;
  return `${seconds}s`;
}

export function formatLength(ms: number) {
  const minutes = Math.round(ms / 60000);
  if (minutes < 60) return `${Math.max(minutes, 1)} min`;
  const hours = Math.floor(minutes / 60);
  return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`;
}
