import { useCallback, useEffect, useState, type CSSProperties } from 'react';
import { ChevronLeft, ChevronRight, CircleAlert, Inbox, ListFilter, LoaderCircle, RefreshCw, Search, Trash2 } from 'lucide-react';
import { NavLink, useNavigate, useParams } from 'react-router-dom';

import { ConfirmDialog } from '@/components/ConfirmDialog';
import { Select, type SelectOption } from '@/components/Select';
import { Toast, type Notice } from '@/components/Toast';
import { deleteMeeting, getApiError, listMeetings } from '@/meeting/Meetingapi';
import { MeetingDetail } from '@/meeting/MeetingDetail';
import { STATUS_LABEL, STATUS_TONE, canDeleteMeeting, deleteMessage, meetingTime, shortWhen } from '@/meeting/labels';
import type { Meeting, MeetingListResponse, MeetingStatus } from '@/meeting/types';
import './pages.css';

const PAGE_SIZE = 25;
const REFRESH_MS = 15000;
const STATUSES: MeetingStatus[] = ['scheduled', 'joining', 'in_progress', 'processing', 'completed', 'failed'];
const STATUS_OPTIONS: SelectOption<MeetingStatus | ''>[] = [
  { value: '', label: 'All meetings' },
  ...STATUSES.map((value) => ({ value, label: STATUS_LABEL[value] })),
];

interface MeetingListItemProps {
  meeting: Meeting;
  index: number;
  onDelete?: (meeting: Meeting) => void;
}

function MeetingListItem({ meeting, index, onDelete }: MeetingListItemProps) {
  const deletable = canDeleteMeeting(meeting);
  return (
    <li className={onDelete ? 'meeting-item with-delete' : 'meeting-item'} style={{ '--i': index } as CSSProperties}>
      <NavLink to={`/meetings/${meeting.meeting_id}`} className="meeting-link">
        <span className={`dot ${STATUS_TONE[meeting.status]}`} aria-hidden="true" />
        <span className="meeting-link-body">
          <span className="meeting-link-top">
            <strong>{meeting.title}</strong>
            <time dateTime={meetingTime(meeting)}>{shortWhen(meetingTime(meeting))}</time>
          </span>
          <span className="meeting-link-sub">
            <span>{STATUS_LABEL[meeting.status]}</span>
            <span aria-hidden="true">·</span>
            <span className="meeting-link-email">{meeting.email_sent_to || meeting.recipient_email || 'Notetaker mailbox'}</span>
          </span>
        </span>
      </NavLink>
      {onDelete && (
        <button
          type="button"
          className="icon-btn row-delete"
          onClick={() => { if (deletable) onDelete(meeting); }}
          aria-disabled={!deletable}
          aria-label={deletable ? `Delete ${meeting.title}` : `${meeting.title} cannot be deleted while the bot is busy`}
          title={deletable ? 'Delete meeting and bot' : 'Make the bot leave first, then delete'}
        >
          <Trash2 size={15} />
        </button>
      )}
    </li>
  );
}

export default function MeetingsPage() {
  const { meetingId } = useParams();
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState<MeetingStatus | ''>('');
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<MeetingListResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [refreshToken, setRefreshToken] = useState(0);
  const [notice, setNotice] = useState<Notice>(null);
  const [toDelete, setToDelete] = useState<Meeting | null>(null);
  const [deleting, setDeleting] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => { setSearch(query.trim()); setOffset(0); }, 300);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    let active = true;
    let inFlight = false;
    const controller = new AbortController();
    const load = async (showLoading: boolean) => {
      if (inFlight) return;
      inFlight = true;
      if (showLoading) setLoading(true);
      try {
        const result = await listMeetings({
          search: search || undefined,
          status: status || undefined,
          sort_by: 'created_at',
          sort_order: 'latest',
          limit: PAGE_SIZE,
          offset,
        }, controller.signal);
        if (active) { setPage(result); setError(''); }
      } catch (requestError) {
        if (active) setError(getApiError(requestError));
      } finally {
        inFlight = false;
        if (active) setLoading(false);
      }
    };
    void load(true);
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void load(false);
    }, REFRESH_MS);
    return () => { active = false; controller.abort(); window.clearInterval(timer); };
  }, [search, status, offset, refreshToken]);

  const handleChange = useCallback((updated: Meeting) => {
    setPage((current) => current && {
      ...current,
      data: current.data.map((item) => (item.meeting_id === updated.meeting_id ? { ...item, ...updated } : item)),
    });
  }, []);

  const handleDeleted = useCallback((deletedId: string, title: string) => {
    setPage((current) => current && {
      ...current,
      total: Math.max(0, current.total - 1),
      data: current.data.filter((item) => item.meeting_id !== deletedId),
    });
    setNotice({ kind: 'success', text: `"${title}" was deleted.` });
    if (deletedId === meetingId) navigate('/meetings', { replace: true });
  }, [meetingId, navigate]);

  async function confirmDelete() {
    if (!toDelete) return;
    setDeleting(true);
    try {
      await deleteMeeting(toDelete.meeting_id);
      handleDeleted(toDelete.meeting_id, toDelete.title);
    } catch (requestError) {
      setNotice({ kind: 'error', text: getApiError(requestError) });
    } finally {
      setDeleting(false);
      setToDelete(null);
    }
  }

  const closeDelete = useCallback(() => setToDelete(null), []);

  const clearNotice = useCallback(() => setNotice(null), []);
  const total = page?.total ?? 0;
  const filtered = Boolean(search || status);

  return (
    <main id="main" className="workspace" data-selected={Boolean(meetingId)}>
      <aside className="list-pane" aria-label="Meetings">
        <div className="list-head">
          <div className="list-title">
            <h1>Meetings</h1>
            <span className="count">{page ? total : ''}</span>
            <button type="button" className="icon-btn" onClick={() => setRefreshToken((token) => token + 1)} disabled={loading} aria-label="Refresh meetings" title="Refresh">
              <RefreshCw size={15} className={loading ? 'spin' : ''} />
            </button>
          </div>
          <div className="input">
            <Search size={15} />
            <label className="sr-only" htmlFor="meeting-search">Search meetings</label>
            <input id="meeting-search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search title or email" maxLength={100} />
          </div>
          <Select className="list-filter" label="Filter by status" icon={<ListFilter size={15} />} value={status} options={STATUS_OPTIONS} onChange={(next) => { setStatus(next); setOffset(0); }} />
        </div>

        <div className="list-scroll">
          {error && !page ? (
            <div className="list-state"><CircleAlert size={20} /><p>{error}</p><button type="button" className="btn" onClick={() => setRefreshToken((token) => token + 1)}>Try again</button></div>
          ) : !page ? (
            <div className="list-state"><LoaderCircle size={20} className="spin" /><p>Loading meetings</p></div>
          ) : page.data.length ? (
            <ul className="meeting-list">{page.data.map((meeting, index) => <MeetingListItem key={meeting.meeting_id} meeting={meeting} index={index} onDelete={setToDelete} />)}</ul>
          ) : (
            <div className="list-state"><Inbox size={20} /><p>{filtered ? 'No meetings match these filters.' : 'No meetings yet. Invite the notetaker to a Teams meeting and it shows up here.'}</p></div>
          )}
          {error && page && <p className="list-error" role="alert"><CircleAlert size={14} /> {error}</p>}
        </div>

        {page && total > PAGE_SIZE && (
          <div className="list-foot">
            <span>{offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}</span>
            <div>
              <button type="button" className="icon-btn" onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))} disabled={offset === 0 || loading} aria-label="Previous page"><ChevronLeft size={16} /></button>
              <button type="button" className="icon-btn" onClick={() => setOffset(offset + PAGE_SIZE)} disabled={offset + PAGE_SIZE >= total || loading} aria-label="Next page"><ChevronRight size={16} /></button>
            </div>
          </div>
        )}
      </aside>

      <section className="detail-pane" aria-label="Meeting details">
        {meetingId ? (
          <MeetingDetail key={meetingId} meetingId={meetingId} onChange={handleChange} onDeleted={handleDeleted} onNotice={setNotice} />
        ) : (
          <div className="detail-empty fade-in">
            <div className="detail-empty-icon"><Inbox size={22} strokeWidth={1.6} /></div>
            <h2>Pick a meeting</h2>
            <p>Its live transcript, minutes and people show up here.</p>
          </div>
        )}
      </section>
      <Toast notice={notice} onClose={clearNotice} />
      {toDelete && (
        <ConfirmDialog title={`Delete "${toDelete.title}"?`} message={deleteMessage(toDelete)} confirmLabel="Delete meeting" danger pending={deleting} onConfirm={() => void confirmDelete()} onCancel={closeDelete} />
      )}
    </main>
  );
}
