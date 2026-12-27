// The ONE place that turns an error into a message for the owner (Vietnamese).
// describeHttp(status, body) -> { text, detail }: `text` is the sentence shown, `detail` the raw server text kept under
// "chi tiết" when the sentence is not the same as what the server said. Reads `detail`, `reason`, `error`, `issues` of the body
// and survives a body it does not recognise. issueText(issue) does the same for the validation issues ({code, message, ...}).
// jobErrorText(job) does it for a failed model job. Pure; tested in tests/editor_frontend/errmsg.test.mjs.

import { storyboardIssueText } from './sbissues.js';
import { FACT_MARK } from './labels.js';

const VI = /[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ]/i;
export const isVietnamese = (s) => VI.test(String(s || ''));
const unquote = (s) => String(s).trim().replace(/^'(.*)'$/s, '$1').replace(/^"(.*)"$/s, '$1');
const STALE = 'Bản này đã đổi ở nơi khác (tab khác hoặc tác vụ nền) kể từ lúc bạn mở.';
const list = (s) => String(s || '').split(/\s*,\s*/).filter(Boolean).join(', ');

/** [pattern, builder(match, body) | string]. The first pattern that matches the raw text wins. */
const CATALOG = [
  // stale revisions
  [/changed since you loaded|base_rev does not match|rev is not the current revision|changed on disk/i, STALE + ' Hãy tải lại phần này rồi sửa lại.'],
  [/base_rev.*required/i, 'Thiếu mã phiên bản của bản đang sửa. Hãy tải lại trang.'],
  // models and jobs
  [/\bmodel\b.*\b(is )?required\b|\bmissing\b.*\bmodel\b|\bmodel\b.*\bmissing\b/i, 'Chưa chọn mô hình. Chọn một mô hình ở ô trên thanh công cụ rồi thử lại.'],
  [/^unknown model/i, 'Không có mô hình này trong danh sách.'],
  [/another model job is running/i, 'Dự án này đang có một tác vụ mô hình chạy. Chờ nó xong hoặc bấm Hủy.'],
  [/this model is not available/i, 'Mô hình này chưa dùng được (thiếu khóa hoặc chưa cấu hình).'],
  [/^job not found/i, 'Không tìm thấy tác vụ này (có thể máy chủ đã khởi động lại).'],
  [/phase must be/i, 'Loại prompt không đúng (chỉ có dàn ý hoặc lời dẫn).'],
  [/unknown chapter\(s\): (.+)/i, (m) => `Chương không có trong dàn ý: ${list(m[1])}.`],
  [/locked beats would be replaced \((.*?)\)/i, (m) => `Có dòng đang khóa sẽ bị viết lại (${list(m[1])}). Mở khóa các dòng đó hoặc chọn viết lại cả dòng khóa.`],
  [/there is no outline yet/i, 'Chưa có dàn ý. Hãy lập hoặc dán dàn ý trước.'],
  [/no outline to approve/i, 'Chưa có dàn ý để duyệt.'],
  [/no narration to approve|no narration yet/i, 'Chưa có lời dẫn.'],
  [/the outline has errors/i, 'Dàn ý còn lỗi nên chưa duyệt được. Xem hộp "Kiểm tra".'],
  [/the narration has errors/i, 'Lời dẫn còn lỗi nên chưa duyệt được. Xem hộp "Kiểm tra".'],
  [/the outline could not be read|outline could not be read/i, 'Không đọc được dàn ý từ văn bản đã dán. Chưa có gì bị ghi đè.'],
  [/the script could not be (read|placed)|script could not be (read|placed)/i, 'Không xếp được lời dẫn từ văn bản đã dán. Chưa có gì bị ghi đè.'],
  [/^(beat|chapter) \S+ (not found|is locked)|beat .* is locked|a locked beat|cannot split|nothing to merge|cannot be moved after itself|is not in chapter|bad operation|unknown operation/i, (m, b, raw) => opError(raw)],
  // library and projects
  [/^artwork not found|^artwork .* not found/i, 'Không có tác phẩm này trong thư viện.'],
  [/^work not found|^work \S+ not found/i, 'Không có mục sách này.'],
  [/^book not found|unknown book/i, 'Không có sách này.'],
  [/book not catalogued/i, 'Sách này chưa có trong danh mục thư viện. Cần dựng lại danh mục (python -m bti.library build).'],
  [/^dossier not found/i, 'Tác phẩm này chưa có hồ sơ.'],
  [/^source not found|source text missing/i, 'Không tìm thấy nguồn hoặc văn bản của nguồn này.'],
  [/book PDF is missing/i, 'Thiếu tệp PDF của sách.'],
  [/^page not found|page is not part of this entry/i, 'Trang này không có trong mục đã chọn.'],
  [/image is not part of this entry/i, 'Hình này không có trong mục đã chọn.'],
  [/slug must match/i, 'Tên thư mục (slug) chỉ gồm chữ thường a-z, số 0-9, dấu - và _, bắt đầu bằng chữ hoặc số, dài tối đa 64 ký tự.'],
  [/slug may not start with/i, 'Tên thư mục không được bắt đầu bằng lab_ hoặc demo_ (dành cho dự án thử).'],
  [/slug must be a string/i, 'Tên thư mục không hợp lệ.'],
  [/project '?([^']+?)'? already exists/i, (m) => `Đã có dự án tên "${m[1]}". Hãy chọn tên khác.`],
  [/^project not found/i, 'Không có dự án này.'],
  [/is protected and cannot be deleted/i, (m, b, raw) => `Dự án này được bảo vệ, không xóa được.`],
  [/a model job is running for this project; cancel it first/i, 'Dự án đang có một tác vụ mô hình chạy. Hủy nó (hoặc chờ nó xong) rồi mới xóa được.'],
  [/a preview is being rendered/i, 'Dự án đang dựng xem thử. Chờ xong rồi mới xóa được.'],
  [/internal error/i, 'Máy chủ gặp lỗi bất ngờ. Xem "chi tiết".'],
  [/symbolic link/i, 'Thư mục dự án là liên kết tượng trưng, từ chối xóa.'],
  [/invalid project path/i, 'Đường dẫn dự án không hợp lệ.'],
  [/type the project id/i, 'Gõ đúng mã dự án để xác nhận xóa.'],
  [/work_ids must be a non-empty list|work_id is required/i, 'Chưa chọn mục sách nào.'],
  [/duplicate work ids/i, 'Có mục sách bị chọn hai lần.'],
  [/pick at most one entry per book/i, 'Mỗi sách chỉ được chọn một mục.'],
  [/give artwork_key or work_ids/i, 'Chọn tác phẩm hoặc chọn mục sách, không chọn cả hai.'],
  [/invalid work id/i, 'Mã mục sách không hợp lệ.'],
  [/exclude must be a list/i, 'Danh sách nguồn bỏ không hợp lệ.'],
  /* worker dscript */
  [/at least one source must stay/i, 'Phải giữ lại ít nhất một nguồn sách.'],
  [/key and with/i, 'Thiếu tác phẩm cần gộp.'],
  [/cannot merge an artwork with itself/i, 'Không gộp một tác phẩm với chính nó.'],
  [/artwork has only one source/i, 'Tác phẩm này chỉ có một nguồn nên không tách được.'],
  // storyboard, media, previews
  [/^licence |licence is missing|object is not public domain/i, (m, b, raw) => licenceText(raw).text],
  [/^validation failed|cannot approve while there are errors|save refused/i, 'Storyboard còn lỗi nên chưa lưu hoặc duyệt được. Xem danh sách lỗi.'],
  [/^storyboard not found/i, 'Dự án chưa có storyboard.'],
  [/storyboard\.json is corrupt/i, 'Tệp storyboard.json bị hỏng.'],
  [/^style not found/i, 'Không có kiểu (style) này.'],
  [/^no audio file/i, 'Dự án chưa có tệp âm thanh.'],
  [/unknown technique|technique is required/i, 'Kỹ thuật không có trong danh sách.'],
  [/^shot not found/i, 'Không tìm thấy cảnh này.'],
  [/^asset not found/i, 'Không tìm thấy hình này.'],
  [/^proposal not found|proposal file was corrupt|proposal has no storyboard/i, 'Đề xuất này không mở được.'],
  [/file too large/i, 'Tệp quá lớn.'],
  [/unsupported file type/i, 'Loại tệp này chưa hỗ trợ.'],
  [/cannot make a thumbnail|cannot extract this image/i, 'Không tạo được ảnh nhỏ từ tệp này.'],
  [/render failed|audio decode failed|ffmpeg failed|audio mux failed/i, 'Dựng hình hoặc âm thanh thất bại trên máy chủ.'],
  [/a preview is limited|width must be|bins must be|w must be|t out of range|t must be a number|t0 and t1|t1 must be|width and fps/i, 'Thông số xem thử không hợp lệ.'],
  [/regions .* required|needs numeric x and y|source and source_id are required|\(object\) is required|storyboard must be an object/i, 'Dữ liệu gửi lên thiếu hoặc không đúng dạng.'],
  [/^not found$/i, 'Không tìm thấy mục này.'],
  /* worker idapply: PUT /api/projects/{pid}/identity */
  [/unknown identity style/i, 'Kiểu mở đầu này không có trong danh sách. Hãy chọn lại ở ô "Kiểu mở đầu và mốc chương".'],
  [/style \(string\) is required/i, 'Chưa chọn kiểu mở đầu và mốc chương.'],
  [/no `?identity`? block|identity styles/i, 'Kiểu dựng của video này chưa có các kiểu mở đầu và mốc chương.'],
];

function opError(raw) {
  let m;
  if ((m = /beat (\S+) not found/i.exec(raw))) return `Không có dòng ${m[1]} (có thể đã bị bỏ). Hãy tải lại.`;
  if ((m = /beat (\S+) is locked/i.exec(raw))) return `Dòng ${m[1]} đang khóa, không sửa được. Bỏ khóa trước.`;
  if (/a locked beat cannot be merged/i.test(raw)) return 'Không gộp được dòng đang khóa.';
  if (/cannot split/i.test(raw)) return 'Không tách được ở vị trí này. Đặt con trỏ vào giữa lời dẫn.';
  if (/nothing to merge/i.test(raw)) return 'Đây là dòng đầu của chương, không có dòng phía trên để gộp.';
  if (/chapter (\S+) not found/i.test(raw)) return `Không có chương ${/chapter (\S+) not found/i.exec(raw)[1]}.`;
  if (/is not in chapter/i.test(raw)) return 'Vị trí đặt dòng không còn nữa. Hãy tải lại.';
  return 'Thao tác này không làm được ở trạng thái hiện tại.';
}

const BY_STATUS = {
  400: 'Máy chủ không hiểu yêu cầu này.',
  401: 'Máy chủ từ chối: chưa được phép.',
  403: 'Máy chủ không cho làm việc này.',
  404: 'Không tìm thấy mục này.',
  405: 'Máy chủ không hỗ trợ thao tác này.',
  408: 'Máy chủ chờ quá lâu.',
  409: 'Việc này xung đột với trạng thái hiện tại của dữ liệu.',
  413: 'Dữ liệu gửi lên quá lớn.',
  415: 'Máy chủ không xử lý được loại tệp này.',
  422: 'Dữ liệu gửi lên không hợp lệ.',
  429: 'Máy chủ đang bận hoặc bị giới hạn lượt gọi. Thử lại sau.',
};
const GENERIC = 'Có lỗi không rõ từ máy chủ. Bản gốc của thông báo nằm ở "chi tiết".';

/** Text the server said, whatever the shape of the body. */
export function rawDetail(status, body) {
  if (body && typeof body === 'object') {
    const d = body.detail;
    if (typeof d === 'string' && d) return d;
    if (Array.isArray(d)) return d.map((x) => (x && typeof x === 'object' ? [(x.loc || []).join('.'), x.msg].filter(Boolean).join(': ') : String(x))).join('; ');
    if (d && typeof d === 'object') return String(d.reason || d.message || d.error || JSON.stringify(d));
    for (const k of ['reason', 'error', 'message']) if (typeof body[k] === 'string' && body[k]) return body[k];
    return '';
  }
  if (typeof body === 'string') return body.trim().slice(0, 400);
  return '';
}

// ---------------------------------------------------------------- codes of the long-job runner and of the stage routes
// Answers carry `{detail, code}`; the sentence comes from the code, never from `detail`. One table per stage because a few codes
// (busy, stale, not_found) mean different things in different stages; the views ask `stageErrorText(stage, e)`. Codes that are
// unique to one stage are also found by describeHttp, so any other view that meets them still speaks Vietnamese.
const AGENT_JOB_RUNNING = 'Agent đang làm một việc khác cho dự án này (chọn hình, sửa bằng lời, dựng bản nháp hoặc chạy tự động). Chờ xong hoặc bấm Dừng rồi thử lại.';       // worker join2: one agent run at a time per project (the pictures agent, a prompt-box turn, a draft)
const TURN_NOT_ESCALATED = 'Lần sửa này không cần agent chọn hình (hoặc đã giao rồi). Gõ yêu cầu mới ở ô trên.';
const CLAUDE_OUTDATED_HEAD = 'Claude Code trên máy chủ quá cũ cho mô hình này';        // worker followups: "Claude Code is too old for this model", code claude_outdated (not a quota)
const LONGJOB_CODES = {
  longjob_missing: 'Máy chủ thiếu bộ chạy việc dài.',
  longjob_not_found: 'Không tìm thấy việc này (có thể máy chủ đã khởi động lại).',
  longjob_running: 'Dự án đang có một việc dài chạy (giọng đọc, bản nháp, xuất video...). Chờ xong hoặc bấm Hủy rồi thử lại.',
  part_timeout: 'Một bước chạy quá lâu nên bị dừng. Bấm chạy lại để làm tiếp, phần đã xong được giữ lại.',
  part_failed: 'Một bước bị lỗi bất ngờ. Bấm chạy lại để thử tiếp.',
  part_stuck: 'Một bước không dừng lại được. Bấm chạy lại sau ít phút.',
  interrupted: 'Máy chủ đã khởi động lại giữa chừng. Bấm chạy lại để làm tiếp, phần đã xong được giữ lại.',
  heavy_unavailable: 'Máy đang bận việc khác nên chưa chạy được. Hãy báo cho chủ máy nếu việc này kéo dài.',
  project_gone: 'Dự án đã bị xóa.',
  longjob_internal: 'Việc bị lỗi không mong đợi trên máy chủ.',
  accept_all_required: 'Dự án chưa có storyboard: chỉ chấp nhận được cả đề xuất, không chọn từng thay đổi.',
  // --- draft and edit (page)
  real_models_off: 'Bản ứng dụng này đang chạy ở chế độ thử nên không gọi mô hình hay dịch vụ bên ngoài. Hãy dùng bản chính.',
};
export const STAGE_CODES = {
  longjob: LONGJOB_CODES,
  voice: {
    narration_missing: 'Chưa có lời dẫn. Hãy làm bước Kịch bản trước.',
    narration_not_approved: 'Lời dẫn chưa được duyệt. Hãy duyệt ở bước Kịch bản rồi quay lại.',
    nothing_to_say: 'Lời dẫn chưa có câu nào để đọc.',
    voice_not_configured: 'Máy này chưa cài giọng đọc. Hãy dùng máy chủ giọng đọc (Windows).',
    voice_busy: 'Giọng đọc của dự án này đang chạy rồi. Chờ nó xong hoặc bấm Hủy.',
    voice_worker_failed: 'Máy đọc giọng bị dừng giữa chừng. Bấm tạo lại để đọc tiếp, các câu đã đọc được giữ lại.',
    voice_chunks_failed: 'Có câu máy chưa đọc được. Bấm tạo lại để thử tiếp.',
    voice_chunks_missing: 'Lời dẫn đã đổi trong lúc đọc. Hãy chạy lại để đọc phần mới.',
    voice_assemble_failed: 'Không ghép được tệp âm thanh.',
    voice_align_failed: 'Không đo được thời điểm từng từ.',
    no_voice: 'Chưa có tệp âm thanh để nghe.',
    no_chunk: 'Câu này chưa được đọc.',
    bad_scope: 'Yêu cầu đọc không hợp lệ.',
    bad_tempo: 'Tốc độ phải nằm trong khoảng cho phép.',
    bad_pad: 'Nhạc nền chỉ có bật hoặc tắt.',
    bad_pronounce: 'Bảng phát âm có dòng không hợp lệ (cần chữ viết và cách đọc, mỗi ô không quá dài).',
  },
  picks: {
    stale: 'Chọn hình đã đổi ở nơi khác (tab khác hoặc tác vụ nền). Đang tải lại bản mới nhất.',
    source_unreachable: 'Nguồn ảnh đang bận hoặc không trả lời. Thử lại sau vài giây.',
    source_error: 'Nguồn ảnh báo lỗi. Thử lại hoặc chọn nguồn khác.',
    not_found: 'Không tìm thấy ảnh này ở nguồn.',
    unknown_source: 'Nguồn ảnh này không có trong danh sách.',
    query_required: 'Gõ từ khóa để tìm.',
    narration_not_approved: 'Lời dẫn chưa được duyệt (hoặc đã đổi sau khi duyệt). Duyệt lời dẫn ở bước Kịch bản trước.',
    picks_have_errors: 'Chọn hình còn lỗi nên chưa duyệt được. Bấm "Kiểm tra" để xem.',
    image_empty: 'Tệp ảnh trống.', image_unreadable: 'Tệp này không phải ảnh đọc được.', image_truncated: 'Tệp ảnh bị cắt dở, không đọc hết được. Tải lại tệp đầy đủ.',
    region_name: 'Tên vùng không hợp lệ (chữ, số, dấu cách, - hoặc _; tối đa 40 ký tự).', region_shape: 'Vùng không hợp lệ.', region_outside: 'Tâm vùng nằm ngoài bức ảnh.',
    confirm_required: 'Cần bạn xác nhận chi phí trước khi chạy.', suggest_off: 'Gợi ý thêm đang tắt trong cấu hình.', suggest_no_key: 'Chưa có khóa You.com trên máy chủ.',
    suggest_failed: 'You.com không trả lời được. Thử lại sau.', suggest_key_refused: 'You.com từ chối khóa của máy chủ. Cần kiểm tra khóa.',
    suggest_quota: 'Tài khoản You.com hết hạn mức hoặc cần thanh toán.', suggest_timeout: 'You.com trả lời quá chậm (hết thời gian chờ). Thử lại sau.',
    suggest_bad_answer: 'You.com từ chối yêu cầu hoặc trả lời sai dạng.', busy: 'Đang có một lượt gợi ý chạy cho dự án này.', too_many: 'Chọn tối đa 40 dòng một lần.',
    video_bad_url: 'Đường dẫn không phải link YouTube hợp lệ (youtube.com/watch?v=... hoặc youtu.be/...).',
    video_bad_range: 'Khoảng thời gian cắt không hợp lệ (từ 0,5 đến 120 giây).',
    video_unreadable: 'Tệp này không phải video đọc được hoặc bị hỏng.',
    video_fetch_failed: 'Không lấy hoặc cắt được đoạn video này.',
    video_timeout: 'Tải đoạn video quá lâu nên đã dừng. Thử lại với đoạn ngắn hơn.',
    video_not_main: 'Video không đặt làm tranh chính được; hãy dùng ảnh tĩnh cho tranh chính.',
    youcom_key_missing: 'Chưa có khóa You.com (YDC_API_KEY) trên máy chủ.',
    tool_missing: 'Máy chủ thiếu công cụ yt-dlp hoặc ffmpeg để xử lý video.',
    // --- dsources
    source_no_key: 'Nguồn này chưa có khóa API trên máy chủ.',
    /* worker c3picks: the agent that chooses the pictures ("Để agent chọn hình", bti/picks/auto): its own failures; the failures of its two runners are the draft's */
    picks_approved: 'Chọn hình đã được duyệt. Chọn lại sẽ phải duyệt lại: hãy xác nhận chọn lại cả những dòng đã có hình.',
    picks_nothing_to_do: 'Mọi dòng lời dẫn đều đã có hình.',
    picks_no_main: 'Chưa chọn tranh chính ở bước Chọn hình.',
    main_asset_unreadable: 'Tranh chính chưa có tệp ảnh đọc được. Chọn lại tranh chính.',
    picks_auto_no_output: 'Agent không viết được tệp kết quả dùng được, kể cả sau một lần nhắc sửa. Chạy lại, hoặc chọn agent khác.',
    picks_auto_limit: 'Agent đã dùng hết giới hạn của một lần chạy mà chưa có kết quả dùng được. Chạy lại để làm tiếp.',
    picks_auto_tampered: 'Agent đã thay đổi tệp ngoài thư mục làm việc của nó. Kết quả bị bỏ; hãy kiểm tra dự án rồi chạy lại.',
    picks_auto_stale: 'Lời dẫn hoặc tranh chính đã đổi trong lúc agent làm việc, nên kết quả không còn khớp. Chạy lại.',
    /* worker join2: one agent run at a time per project (the pictures agent, a prompt-box turn and a draft) */
    agent_job_running: AGENT_JOB_RUNNING,
    turn_not_escalated: TURN_NOT_ESCALATED,
  },
  export: {
    youtube_title_needed: 'Hãy chọn tựa YouTube trước.',
    thumbnail_regions_needed: 'Hãy đặt tên cho một vùng chi tiết trên tranh chính.',
    thumbnail_prompt_template_missing: 'Chưa có mẫu hướng dẫn viết prompt ảnh bìa.',
    thumbnail_prompt_invalid: 'Prompt ảnh bìa không đúng yêu cầu.',
    thumbnail_prompt_no_output: 'Agent chưa viết được prompt ảnh bìa.',
    no_storyboard: 'Chưa có storyboard. Hãy dựng hình ở bước "Dựng hình" trước.',
    not_approved: 'Storyboard chưa được duyệt. Mở bước "Dựng hình" và bấm Duyệt.',
    approval_stale: 'Storyboard đã đổi sau khi duyệt. Mở bước "Dựng hình" và duyệt lại.',
    storyboard_unreadable: 'Không đọc được tệp storyboard của dự án.',
    no_audio: 'Chưa có tệp giọng đọc. Hãy làm bước "Giọng đọc" trước.',
    no_timing: 'Chưa có tệp thời điểm của từng từ (timing). Hãy làm bước "Giọng đọc" trước.',
    busy: 'Dự án này đang xuất video rồi. Chờ xong hoặc bấm Hủy.',
    render_failed: 'Dựng hình bị dừng giữa chừng. Bấm "Xuất video" lần nữa để làm tiếp: những đoạn đã dựng xong được giữ lại.',
    frames_mismatch: 'Số khung hình của video không đúng với kế hoạch, nên đã dừng để không tạo ra tệp sai.',
    join_failed: 'Không ghép được các đoạn video lại với nhau.',
    part_missing: 'Thiếu một đoạn video đã dựng. Bấm "Xuất video" lần nữa.',
    mux_failed: 'Không ghép được tiếng và mục lục vào video.',
    plan_failed: 'Không lên được kế hoạch xuất. Storyboard có thể đang có lỗi: thử mở bước "Dựng hình".',
  },
  draft: {
    draft_not_ready: 'Chưa đủ dữ liệu để dựng bản nháp: xong bước Giọng đọc và Chọn hình trước.',
    agy_missing: 'Máy này chưa có chương trình agy hoặc chưa đăng nhập. Dùng "Dựng tự động" hoặc cài và đăng nhập agy.',
    scope_needs_storyboard: 'Dựng lại một chương cần storyboard có sẵn. Hãy dựng cả video trước.',
    bad_provider: 'Cách dựng bản nháp không hợp lệ.',
    bad_model: 'Mô hình này không có trong danh sách.',
    bad_chapters: 'Danh sách chương không hợp lệ.',
    unknown_chapter: 'Có chương không nằm trong lời dẫn.',
    busy: 'Dự án này đang dựng bản nháp rồi. Chờ xong hoặc bấm Dừng.',
    picks_missing: 'Chưa có danh sách hình đã duyệt. Làm bước Chọn hình trước.',
    timing_missing: 'Chưa có tệp thời điểm từng từ. Làm bước Giọng đọc trước.',
    picks_no_main: 'Chưa chọn tranh chính ở bước Chọn hình.',
    draft_tampered: 'Lần dựng bị bỏ vì agent đã đổi tệp ngoài thư mục làm việc của nó. Không có gì được lấy từ lần đó.',
    draft_no_output: 'Agent không viết ra tệp nào để dùng. Thử dựng lại hoặc dùng "Dựng tự động".',
    agy_auth: 'Chương trình agy chưa đăng nhập. Đăng nhập agy trên máy chủ (trong phiên làm việc của bạn) rồi thử lại.',
    agy_busy: 'Agent đang bận với một lần dựng khác. Chờ xong rồi thử lại.',
    agy_config: 'Chương trình agy trên máy này quá cũ hoặc thiếu tùy chọn cần dùng.',
    agy_error: 'Agent báo lỗi khi dựng. Thử lại, hoặc dùng "Dựng tự động".',
    agy_model: 'Mô hình đã chọn không dùng được. Chọn mô hình khác.',
    agy_no_result: 'Agent kết thúc mà không trả kết quả. Xem bản ghi của lần chạy rồi thử lại.',
    agy_rate_limit: 'Agent bị giới hạn lượt dùng hoặc hết hạn mức. Thử lại sau.',
    agy_timeout: 'Agent chạy quá thời gian cho phép nên bị dừng. Thử dựng từng chương.',
    /* worker claudeprov: the second runner, Claude Code (`claude`) */
    claude_missing: 'Chưa cài Claude Code (lệnh `claude`) trên máy chủ. Cài Claude Code, đăng nhập một lần bằng lệnh `claude auth login`, rồi thử lại.',
    claude_auth: 'Claude Code trên máy chủ chưa đăng nhập. Hãy đăng nhập một lần trên máy chủ bằng lệnh `claude auth login`, rồi thử lại.',
    claude_rate_limit: 'Hạn mức của gói Claude Code đã dùng hết hoặc bị giới hạn. Đợi hết chu kỳ hoặc chọn agent khác.',
    claude_model: 'Claude Code không nhận ra tên mô hình này. Chọn mô hình khác.',
    claude_config: 'Claude Code trên máy chủ không dùng được cho việc này (quá cũ hoặc không chạy được). Chạy `claude update` trên máy chủ rồi thử lại.',
    claude_outdated: `${CLAUDE_OUTDATED_HEAD}. Chạy \`claude update\` trên máy chủ rồi thử lại.`,        // worker followups: the server's own sentence adds the versions (stageJobErrorText)
    claude_error: 'Claude Code báo lỗi khi chạy. Thử lại, hoặc dùng "Dựng tự động".',
    claude_no_result: 'Claude Code dừng mà không trả kết quả. Xem bản ghi của lần chạy rồi thử lại.',
    claude_timeout: 'Agent chạy quá thời gian cho phép nên bị dừng. Thử dựng từng chương.',
    // brief 4.5, part A: the Codex runner (the sentences of bti/draft/run.py)
    codex_missing: 'Chưa cài Codex (lệnh `codex`) trên máy chủ. Cài bằng lệnh `npm install -g @openai/codex`, đăng nhập một lần bằng lệnh `codex login`, rồi thử lại.',
    codex_auth: 'Codex trên máy chủ chưa đăng nhập. Hãy đăng nhập một lần trên máy chủ bằng lệnh `codex login`, rồi thử lại.',
    codex_rate_limit: 'Hạn mức Codex của tài khoản ChatGPT đã dùng hết hoặc bị giới hạn. Đợi hết chu kỳ hoặc chọn agent khác.',
    codex_model: 'Codex không nhận ra tên mô hình này (hoặc tài khoản chưa được dùng nó). Chọn mô hình khác.',
    codex_config: 'Codex trên máy chủ không dùng được cho việc này (quá cũ hoặc không chạy được). Cập nhật bằng lệnh `npm install -g @openai/codex` trên máy chủ rồi thử lại.',
    codex_error: 'Codex báo lỗi khi chạy. Thử lại, hoặc chọn agent khác.',
    codex_no_result: 'Codex dừng mà không trả kết quả. Xem bản ghi của lần chạy rồi thử lại.',
    codex_timeout: 'Agent chạy quá thời gian cho phép nên bị dừng. Thử dựng từng chương.',
    edit_outside_scope: 'Agent đã thay đổi phần ngoài phạm vi được chỉ định hoặc cảnh đang khóa.',
    edit_no_storyboard: 'Chỉ sửa bằng prompt khi dự án đã có storyboard.',
    edit_bad_scope: 'Phạm vi sửa không hợp lệ (cần chọn cảnh, chương hoặc cả video).',
    edit_empty_instruction: 'Chưa nhập yêu cầu sửa (hãy gõ hướng dẫn cho agent).',
    edit_needs_agy: 'Sửa bằng prompt cần dùng agent agy, không dùng được chế độ tự động.',
    edit_no_change: 'Agent không thay đổi gì trong storyboard.',
    compile_error: 'Không thể ghép các cảnh do có lỗi thông số hoặc cú pháp.',
    edit_degraded: 'Lần sửa bị từ chối vì có cảnh bị hạ cấp hoặc không đầy đủ.',
    // --- dsources: draft turn and undo error codes
    bad_action: 'Thao tác không hợp lệ.',
    not_needs_choice: 'Lượt sửa này không cần chọn tiếp.',
    turn_data_lost: 'Dữ liệu của lượt sửa này không còn lưu.',
    already_undone: 'Lượt sửa này đã được hoàn tác trước đó rồi.',
    turn_not_applied: 'Lượt sửa này chưa được áp dụng nên không hoàn tác được.',
    undo_unavailable: 'Bản nháp trước lượt này không còn lưu.',
    undo_conflict: 'Không hoàn tác được vì một số cảnh đã bị thay đổi sau lượt này.',
    undo_failed: 'Hoàn tác lượt sửa thất bại.',
    escalate: 'Yêu cầu này cần xem kỹ hơn hoặc sửa nhiều hơn phần đã chọn. Hãy chọn phần rộng hơn hoặc nói cụ thể hơn.',
    // --- draft and edit (page)
    stale_revision: 'Storyboard đã đổi ở nơi khác kể từ lúc bạn mở. Tải lại trang rồi gửi lại.',
    edit_locked_changed: 'Có cảnh đang khóa bị đổi, nên lần sửa bị bỏ. Mở khóa cảnh đó rồi thử lại.',
    compile_empty: 'Agent không đưa ra cảnh nào để ghép.',
    main_asset_unreadable: 'Không đọc được tranh chính của dự án.',
    picks_shape: 'Danh sách hình đã chọn bị sai cấu trúc. Làm lại bước Chọn hình.',
    project_missing: 'Không tìm thấy dự án này.',
    spec_invalid: 'Agent trả về các cảnh sai cấu trúc nên không ghép được.',
    storyboard_corrupt: 'Tệp storyboard của dự án bị hỏng.',
    template_missing: 'Máy chủ thiếu tệp lời nhắc cho việc này.',
    timing_shape: 'Tệp thời điểm từng từ sai cấu trúc. Làm lại bước Giọng đọc.',
    workspace_invalid: 'Thư mục làm việc của agent không dùng được. Thử lại.',
    cancelled: 'Việc đã bị dừng.',
    edit_failed: 'Lần sửa này không làm xong vì một lỗi không rõ. Thử lại, hoặc nói rõ hơn.',
  },
  // --- draft and edit (page): the model settings
  settings: {
    invalid_payload: 'Cài đặt gửi lên không hợp lệ.',
    setting_needs_owner: 'Chỉ chủ dự án mới được đổi cài đặt tự chạy cho dự án mới.',
    unknown_role: 'Có việc không có trong danh sách việc.',
    invalid_model: 'Có việc chưa chọn mô hình.',
    agentic_role_needs_agy: 'Việc dựng và sửa sâu cần mô hình chạy qua agy, qua Claude Code hoặc qua Codex.',      // worker claudeprov: Claude Code now counts
    unknown_model: 'Có mô hình không có trong danh sách.',
    /* worker agentpick: the agent select and the default agent */
    unknown_agent: 'Agent này không có trong danh sách agent.',
    unknown_step: 'Bước này không có trong danh sách bước.',
    agent_unavailable: 'Agent đang chọn chưa dùng được trên máy này.',
  },
  /* worker c1state: the refusals every page can meet (the server now gives each one a code, see bti/editor/hints.py). Where the server's
     own text already has an exact sentence (it names the beat, the shot, the field), BY_CODE_HTTP below keeps that one and uses these
     only when the text has none. */
  /* worker join: the refusals of the typed operations (bti/ops, docs/OPS.md) that the instruction box shows to a person. The operations are made
     by a model, so every sentence says what could not be done and what to say or choose instead; none shows an id. */
  ops: {
    unknown_op: 'Yêu cầu sửa này dùng một thao tác không có nên chưa làm. Hãy nói lại yêu cầu.',
    unknown_shot: 'Không có cảnh này trong storyboard. Chọn lại cảnh cần sửa.',
    unknown_overlay: 'Cảnh này không có lớp phủ đó. Chọn lại lớp phủ cần sửa.',
    unknown_beat: 'Không có đoạn lời dẫn này. Chọn lại đoạn cần sửa.',
    unknown_asset: 'Không có hình này trong dự án. Chọn hình khác, hoặc nhập hình trước.',
    unknown_region: 'Hình này không có vùng đó. Thêm vùng trước, hoặc chọn vùng khác.',
    unknown_param: 'Kỹ thuật này không có thông số đó. Chọn thông số khác.',
    unknown_slot: 'Kỹ thuật này không có chỗ đặt hình đó. Chọn chỗ khác.',
    wrong_technique_kind: 'Kỹ thuật này không dùng được ở chỗ này: cảnh và lớp phủ dùng hai loại kỹ thuật khác nhau. Chọn kỹ thuật khác.',
    technique_unavailable: 'Kỹ thuật này chưa dựng được. Chọn kỹ thuật khác.',
    slot_kind_mismatch: 'Hình này không hợp với chỗ đặt: chỗ đó cần loại khác (ảnh, video hoặc mặt nạ). Chọn hình khác.',
    unknown_ref: 'Yêu cầu nhắc tới một thứ chưa được tạo ở bước trước. Hãy nói lại yêu cầu.',
    duplicate_ref: 'Yêu cầu đặt hai thứ mới cùng một tên. Hãy nói lại yêu cầu.',
    shot_too_short: 'Chỗ cắt này làm một cảnh ngắn hơn 0,2 giây. Chọn thời điểm khác.',
    not_consecutive: 'Các cảnh được chọn không nằm kề nhau. Chọn các cảnh liền nhau.',
    span_mismatch: 'Các cảnh mới không khớp với khoảng thời gian của các cảnh bị thay. Hãy nói lại yêu cầu.',
    locked: 'Cảnh hoặc lớp phủ này đang khóa nên không sửa được. Mở khóa trước.',
    out_of_scope: 'Yêu cầu này chạm tới phần ngoài phạm vi bạn đã chọn nên chưa làm. Chọn phạm vi rộng hơn, hoặc nói cụ thể hơn.',
    undo_conflict: 'Không hoàn tác được vì có phần đã bị sửa tiếp sau lần sửa này. Hoàn tác các lần sửa sau trước, hoặc để nguyên phần đó.',
    undo_unavailable: 'Không hoàn tác được lần sửa này vì bản lưu của nó đã bị xóa bớt. Hãy sửa lại bằng một yêu cầu mới.',
    batch_not_found: 'Không tìm thấy lần sửa này trong lịch sử thay đổi.',
    import_failed: 'Không nhập được hình này vào dự án. Chọn hình khác hoặc nguồn khác.',
    audio_decode_failed: 'Không đọc được tệp âm thanh của dự án. Hãy làm lại bước "Giọng đọc".',
    image_too_small: 'Ảnh này quá nhỏ để dùng. Chọn ảnh lớn hơn.',
  },
  api: {
    project_not_found: 'Không có dự án này.',
    storyboard_not_found: 'Dự án chưa có storyboard.',
    validation_failed: 'Storyboard còn lỗi nên chưa lưu hoặc duyệt được. Xem danh sách lỗi.',
    save_refused: 'Storyboard còn lỗi nên chưa lưu hoặc duyệt được. Xem danh sách lỗi.',
    storyboard_has_errors: 'Storyboard còn lỗi nên chưa làm tiếp được. Xem danh sách lỗi, sửa rồi thử lại.',
    storyboard_incomplete: 'Còn cảnh chưa đủ hình hoặc đoạn phim nên chưa duyệt được. Xem danh sách lỗi để biết cảnh nào.',
    style_not_found: 'Không có kiểu (style) này.',
    nothing_to_restore: 'Storyboard vẫn đọc được bình thường nên không có gì để khôi phục.',
    no_history_copy: 'Trong lịch sử của dự án không còn bản storyboard nào đọc được. Hãy dựng bản nháp mới ở bước "Dựng hình".',
    history_file_not_found: 'Không thấy bản lưu này trong lịch sử của dự án. Chọn bản khác.',
    history_file_unreadable: 'Bản lưu này trong lịch sử không đọc được. Chọn bản khác.',
    unknown_technique: 'Kỹ thuật không có trong danh sách.',
    shot_not_found: 'Không tìm thấy cảnh này.',
    no_audio_file: 'Dự án chưa có tệp âm thanh. Hãy làm bước "Giọng đọc" trước.',
    preview_too_long: 'Đoạn xem thử quá dài. Chọn đoạn ngắn hơn.',
    preview_too_many_frames: 'Đoạn xem thử có quá nhiều khung hình. Chọn đoạn ngắn hơn.',
    job_not_found: 'Không tìm thấy tác vụ này (có thể máy chủ đã khởi động lại).',
    asset_not_found: 'Không tìm thấy hình này.',
    licence_rejected: 'Giấy phép của ảnh này không được chấp nhận. Chọn ảnh khác.',
    unsupported_file_type: 'Loại tệp này chưa hỗ trợ. Chọn ảnh (jpg, png, webp) hoặc video (mp4, mov, webm, m4v).',
    file_too_large: 'Tệp quá lớn (tối đa 80 MB). Chọn tệp nhỏ hơn.',
    thumbnail_failed: 'Không tạo được ảnh nhỏ từ tệp này.',
    proposal_not_found: 'Không tìm thấy đề xuất này.',
    proposal_corrupt: 'Tệp đề xuất này bị hỏng nên đã được cất đi. Hãy dựng bản nháp mới.',
    proposal_malformed: 'Đề xuất này sai cấu trúc nên không dùng được. Hãy dựng bản nháp mới.',
    proposal_has_errors: 'Storyboard trong đề xuất còn lỗi nên chưa nhận được. Hãy dựng bản nháp mới.',
    unknown_change_ids: 'Có thay đổi không còn trong đề xuất. Mở lại đề xuất rồi chọn lại.',
    turn_not_found: 'Không tìm thấy lượt sửa này.',
    turn_frame_not_found: 'Không có ảnh của cảnh này cho lượt sửa. Bản lưu của lượt đó có thể không còn.',
    edit_running: 'Đang có một yêu cầu sửa chạy nên chưa xóa được lịch sử. Hãy hủy tác vụ trước.',
    export_file_not_found: 'Không tìm thấy tệp này trong thư mục xuất. Có thể nó đã bị xóa.',
    model_unavailable: 'Mô hình này chưa dùng được trên máy này (thiếu khóa hoặc chưa cài). Chọn mô hình khác.',
    model_invalid: 'Tên mô hình gửi lên không hợp lệ. Chọn một mô hình ở ô trên thanh công cụ rồi thử lại.',
    prompt_error: 'Chưa tạo được lời nhắc từ dàn ý và lời dẫn hiện có. Kiểm tra hai phần đó rồi thử lại.',
    outline_unreadable: 'Không đọc được dàn ý từ văn bản đã dán. Chưa có gì bị ghi đè.',
    narration_unreadable: 'Không xếp được lời dẫn từ văn bản đã dán. Chưa có gì bị ghi đè.',
    document_invalid: 'Dữ liệu gửi lên sai cấu trúc nên chưa lưu được. Hãy tải lại trang rồi sửa lại.',
    outline_has_errors: 'Dàn ý còn lỗi nên chưa duyệt được. Xem hộp "Kiểm tra".',
    narration_has_errors: 'Lời dẫn còn lỗi nên chưa duyệt được. Xem hộp "Kiểm tra".',
    locked_beats: 'Có dòng đang khóa sẽ bị viết lại. Mở khóa các dòng đó hoặc chọn viết lại cả dòng khóa.',
    op_invalid: 'Thao tác này không làm được ở trạng thái hiện tại. Hãy tải lại rồi làm lại.',
    merge_refused: 'Không gộp được hai tác phẩm này. Hãy chọn hai tác phẩm khác nhau.',
    split_refused: 'Không tách được mục này ra khỏi tác phẩm.',
    project_create_refused: 'Chưa tạo được dự án. Kiểm tra tên thư mục và các mục sách đã chọn rồi thử lại.',
    project_source_missing: 'Thiếu tệp nguồn của tác phẩm này trong thư viện. Hãy báo cho người quản lý máy.',
    picks_error: 'Phần chọn hình gặp lỗi. Thử lại, hoặc xem "chi tiết".',
    bad_text_character: 'Văn bản có ký tự lạ nên chưa lưu được. Hãy xóa ký tự đó rồi gửi lại.',
    source_unavailable: 'Nguồn bên ngoài đang bận hoặc không trả lời. Thử lại sau vài giây.',
    source_timeout: 'Nguồn bên ngoài trả lời quá chậm. Thử lại sau.',
    invalid_field: 'Dữ liệu gửi lên không hợp lệ.',
    // only a program meets these (a wrong route or method, a body of the wrong shape): one shared sentence
    route_not_found: 'Yêu cầu gửi lên máy chủ không đúng dạng. Hãy tải lại trang rồi thử lại. Nếu vẫn lỗi, báo cho người quản lý máy.',
    method_not_allowed: 'Yêu cầu gửi lên máy chủ không đúng dạng. Hãy tải lại trang rồi thử lại. Nếu vẫn lỗi, báo cho người quản lý máy.',
    invalid_request: 'Yêu cầu gửi lên máy chủ không đúng dạng. Hãy tải lại trang rồi thử lại. Nếu vẫn lỗi, báo cho người quản lý máy.',
    accept_invalid: 'Yêu cầu gửi lên máy chủ không đúng dạng. Hãy tải lại trang rồi thử lại. Nếu vẫn lỗi, báo cho người quản lý máy.',
    /* worker c5cli: the refusals of the rule "who may approve a gate" (bti/auto.py). The page itself sends no actor, so only a program in a terminal meets these. */
    gate_needs_human: 'Cổng này chỉ chủ dự án duyệt được. Hãy duyệt trên trang, hoặc bật "Cho agent tự chạy dự án này" và cho phép cổng này.',
    auto_needs_human: 'Chỉ chủ dự án đổi được việc cho agent tự chạy. Hãy đổi trên trang.',
    spend_needs_human: 'Việc tốn tiền luôn cần bạn: agent không được tự chạy.',
  },
  /* worker c6auto: the refusals of "Chạy tự động" (bti/auto_run/api.py). A dozen other codes the run meets are already here (longjob_running, script_job_running). */
  autorun: {
    auto_not_enabled: 'Chạy tự động đang tắt cho dự án này. Hãy bật "Cho agent tự chạy dự án này" rồi bấm lại.',
    auto_running: 'Dự án này đang chạy tự động rồi. Chờ nó xong, hoặc bấm "Dừng".',
    auto_run_not_found: 'Không tìm thấy lần chạy tự động này.',
  },
};
const AMBIGUOUS = new Set(['busy', 'stale', 'not_found']);
const UNIQUE_CODES = (() => {
  const out = {};
  for (const table of Object.values(STAGE_CODES)) for (const [k, v] of Object.entries(table)) if (!AMBIGUOUS.has(k) && !(k in out)) out[k] = () => v;
  return out;
})();
/** The Vietnamese sentence of an error of stage `stage` (voice | picks | export | draft) by its `code`; other errors go through describeError. */
export function stageErrorText(stage, e) {
  const code = e?.body && typeof e.body === 'object' ? e.body.code : null;
  const t = typeof code === 'string' ? STAGE_CODES[stage]?.[code] || LONGJOB_CODES[code] : null;
  return t ? { text: t, detail: '' } : describeError(e);
}
/** The same for a failed long job (`job.error_code`); falls back to jobErrorText. */
export function stageJobErrorText(stage, job) {
  if (job?.error_code === 'claude_outdated' && typeof job.error === 'string' && job.error.startsWith(CLAUDE_OUTDATED_HEAD)) return { text: job.error, detail: '' };       // the server's sentence names the versions the answer stated
  if (job?.error_code === 'codex_config' && typeof job.error === 'string' && job.error.startsWith('Codex trên máy này quá cũ (thiếu ')) return { text: job.error, detail: '' };
  const t = job?.error_code && (STAGE_CODES[stage]?.[job.error_code] || LONGJOB_CODES[job.error_code]);
  return t ? { text: t, detail: '' } : jobErrorText(job);
}

/** Vietnamese message for an HTTP error. Never returns an empty text. */
const BY_CODE_HTTP = {
  ...UNIQUE_CODES,
  too_large: () => 'Dữ liệu gửi lên quá lớn (trên 8 MB) nên máy chủ không nhận. Thu nhỏ tệp hoặc bớt nội dung rồi thử lại.',
  project_busy: () => 'Dự án đang được lưu hoặc xử lý ở chỗ khác nên chưa xóa được. Đợi vài giây rồi thử lại.',
  too_deep: () => 'Dữ liệu gửi lên có cấu trúc lồng quá sâu nên máy chủ từ chối.',
  project_file_damaged: () => 'Tệp project.json của dự án này bị hỏng nên ứng dụng không xóa được. Hãy sửa hoặc xóa thư mục dự án bằng tay trong máy chủ.',
  undrawable: () => 'Storyboard có chỗ không vẽ được nên chưa duyệt được. Xem danh sách các shot bị lỗi.',
  render_failed: (b) => renderFailText(b),
  /* worker dscript */
  at_least_one_source: () => 'Phải giữ lại ít nhất một nguồn sách.',
  /* worker mediafix */
  source_rate_limited: (b) => sourceLimitText(b),
  /* worker mediafix3: a map was asked for without a place (an old or damaged source id): never drawn for a guessed place */
  map_place_unknown: () => 'Không biết bản đồ này ở đâu nên không vẽ được. Hãy tìm lại địa điểm rồi chọn lại.',
  /* worker agentpick: the server's own sentence says which agent cannot run and why (Vietnamese, from the agent's check) */
  agent_unavailable: (b) => (typeof b?.detail === 'string' && isVietnamese(b.detail) ? b.detail : STAGE_CODES.settings.agent_unavailable),
};
/* worker c1state: the codes the server now adds to refusals it used to send without one. A sentence made from the server's own text
   (it names the beat, the shot, the field) is exact, so it stays; the code's own sentence answers when the text has none. */
const c1stateTextSentence = (b) => { const t = describeHttp(0, { detail: b?.detail }).text; return t === GENERIC || t === BY_STATUS[404] ? null : t; };
// these answer with their own sentence whatever the text says: only a program meets the first four (one shared sentence); for the others the code is
// certain and its sentence says what to do, where the older sentence of the text only says what is wrong
const C1STATE_OWN = ['route_not_found', 'method_not_allowed', 'file_too_large', 'unsupported_file_type', 'preview_too_long',
  'preview_too_many_frames', 'proposal_not_found', 'proposal_corrupt', 'proposal_malformed', 'no_audio_file', 'model_unavailable'];
for (const [k, v] of Object.entries(STAGE_CODES.api)) BY_CODE_HTTP[k] = C1STATE_OWN.includes(k) ? () => v : (b) => c1stateTextSentence(b) || v;
for (const k of ['stale_revision', 'unknown_chapter', 'unknown_model', 'storyboard_corrupt']) {      // codes the stage tables already had: the text still wins
  const own = BY_CODE_HTTP[k];
  BY_CODE_HTTP[k] = (b) => c1stateTextSentence(b) || own(b);
}
/* brief 2: the refusals of the web research of a painting (bti/editor/research_api.py). Each code is the research's own. */
const RESEARCH_CODES = {
  web_off: 'Tìm kiếm web đang tắt. Hãy bật nó trên trang cài đặt rồi thử lại.',
  web_no_key: 'Máy chủ chưa có khóa You.com (YDC_API_KEY) nên chưa nghiên cứu được.',
  spend_cap: 'You.com báo tài khoản đã hết tiền hoặc chạm hạn mức chi. Hãy nạp thêm rồi thử lại.',
  research_budget: 'Lần nghiên cứu đã dùng hết số lần gọi hoặc số tiền cho phép.',
  already_in_library: 'Bức tranh này đã có trong thư viện (từ sách). Hãy mở hồ sơ của nó để thêm nghiên cứu web.',
  research_exists: 'Bức tranh này đang có một lần nghiên cứu chưa xong. Hãy nhận, bỏ hoặc dừng lần đó trước.',
  research_not_ready: 'Lần nghiên cứu này chưa xong nên chưa nhận được.',
  research_not_found: 'Không có lần nghiên cứu này (có thể đã bị xóa).',
  research_final: 'Lần nghiên cứu này đã nhận hoặc đã bỏ. Hãy bắt đầu một lần mới.',
  research_no_question: 'Lần nghiên cứu này không còn chờ câu trả lời.',
  research_no_text: 'Lần nghiên cứu này chưa có bài.',
  research_page_not_found: 'Không có trang nguồn này trong lần nghiên cứu.',
};
for (const [k, v] of Object.entries(RESEARCH_CODES)) BY_CODE_HTTP[k] = () => v;
for (const [k, status] of Object.entries({ bad_request: 400, forbidden: 403, conflict: 409, unsupported_media: 415 })) BY_CODE_HTTP[k] = () => BY_STATUS[status];
/* worker join: the operations' own sentences (STAGE_CODES.ops) answer describeHttp, also where a stage table has the same code (`undo_conflict`
   and `undo_unavailable` of a draft turn: the draft views read their own table through stageErrorText, which is not changed). */
for (const [k, v] of Object.entries(STAGE_CODES.ops)) BY_CODE_HTTP[k] = () => v;
/* worker mediafix: a picture source answered "too many requests". `b` is the error body or a search error entry
   ({code: 'source_rate_limited', retry_after: seconds | null}); the time is rounded UP to whole minutes, and left out when the source gave none. */
export function sourceLimitText(b) {
  const s = Number(b?.retry_after);
  return Number.isFinite(s) && s > 0 ? `Nguồn ảnh đang giới hạn lượt tải. Thử lại sau khoảng ${Math.max(1, Math.ceil(s / 60))} phút.` : 'Nguồn ảnh đang giới hạn lượt tải. Thử lại sau.';
}
/** "Không dựng được shot s0012 (CAM-01): ..." from the 422 `render_failed` body ({shot, overlay, technique}). */
export function renderFailText(b) {
  const where = b?.shot ? `shot ${b.shot}${b.overlay ? `, lớp phủ ${b.overlay}` : ''}` : 'một shot';
  const asset = b?.asset ? `, hình ${b.asset}` : '';
  if (b?.asset) return `Không dựng được hình của ${where}${asset}: tệp ảnh bị hỏng hoặc không đọc được. Thay bằng ảnh khác ở tab Hình.`;
  return `Không dựng được hình của ${where}${b?.technique ? ` (kỹ thuật ${b.technique})` : ''} với các giá trị hiện tại. Sửa tham số của nó hoặc đổi sang kỹ thuật khác.`;
}
const DATA_ERROR = { project: 'Tệp project.json của dự án bị hỏng hoặc sai dạng.', source: 'Văn bản nguồn của dự án bị hỏng hoặc không đọc được (không phải UTF-8).', library: 'Một tệp của thư viện sách bị hỏng.', timing: 'Tệp thời gian (timing) của dự án bị thiếu hoặc hỏng.', storyboard: 'Tệp storyboard của dự án bị hỏng hoặc thiếu.', script: 'Tệp dàn ý hoặc lời dẫn của dự án bị hỏng. Bản dán gần nhất (nếu có) vẫn được giữ.', voice: 'Tệp giọng đọc của dự án bị hỏng.', picks: 'Tệp chọn hình (picks.json) của dự án bị hỏng.', export: 'Tệp kết quả xuất video của dự án bị hỏng.', draft: 'Tệp bản nháp của dự án bị hỏng.', style: 'Không đọc được kiểu (style) mà dự án dùng.' };
export function describeHttp(status, body) {
  const raw = rawDetail(status, body);
  const s = unquote(raw);
  const byCode = body && typeof body === 'object' && typeof body.code === 'string' ? BY_CODE_HTTP[body.code] : null;
  if (byCode) return { text: byCode(body), detail: body.code === 'render_failed' ? '' : raw };   // the sentence comes from the code, the shot and the asset; the server's own text is never shown
  if (body && typeof body === 'object' && typeof body.data_error === 'string') return { text: DATA_ERROR[body.data_error] || 'Dữ liệu của dự án không dùng được.', detail: raw };
  if (s) {
    for (const [re, out] of CATALOG) {
      const m = re.exec(s);
      if (!m) continue;
      let text = typeof out === 'function' ? out(m, body, s) : out;
      if (status === 422 && Array.isArray(body?.issues) && body.issues.length && /còn lỗi|Storyboard còn lỗi/.test(text)) {
        const n = body.issues.filter((i) => !i.level || i.level === 'error').length || body.issues.length;
        text = text.replace(/ nên chưa/, ` (${n} lỗi) nên chưa`);
      }
      return { text, detail: s !== text ? raw : '' };
    }
    const g = GATES.find(([re]) => re.test(s));
    if (g) return { text: BUILD[g[1]]({}, s), detail: raw };
    if (isVietnamese(s)) return { text: s, detail: '' };       // the server already speaks Vietnamese here
  }
  const text = BY_STATUS[status] || (status >= 500 ? `Máy chủ gặp lỗi (mã ${status}).` : GENERIC);
  return { text, detail: raw };
}

/** Any thrown value: an ApiError (has status and body), a network failure, or something else. */
export function describeError(e) {
  if (e && typeof e === 'object' && 'status' in e && 'body' in e) return describeHttp(e.status, e.body);
  const msg = String(e?.message ?? e ?? '');
  if (e?.name === 'TypeError' || /failed to fetch|networkerror|load failed/i.test(msg)) return { text: 'Không kết nối được máy chủ. Kiểm tra máy chủ còn chạy không rồi thử lại.', detail: msg };
  if (isVietnamese(msg)) return { text: msg, detail: '' };
  return { text: msg ? 'Có lỗi: ' + (msg.length > 160 ? 'xem "chi tiết".' : msg) : GENERIC, detail: msg && msg.length > 160 ? msg : '' };
}
export const errorText = (e) => describeError(e).text;

// ---------------------------------------------------------------- failed model jobs
export function jobErrorText(job) {
  const raw = String(job?.error || '');
  const kind = job?.error_kind;
  const num = (re) => (re.exec(raw) || [])[1];
  let text;
  switch (kind) {
    case 'timeout': text = 'Mô hình không trả lời kịp.'; break;
    case 'rate_limit': text = /Claude Code|Codex/.test(raw) && isVietnamese(raw) ? raw : 'Mô hình bị giới hạn lượt gọi hoặc đã hết hạn mức.'; break;       // worker claudeprov: Claude Code's own sentence carries the time it opens again
    case 'auth': text = /Claude Code|Codex/.test(raw) && isVietnamese(raw) ? raw : 'Nhà cung cấp mô hình từ chối khóa truy cập. Kiểm tra khóa và quyền của nó.'; break;
    case 'config': text = isVietnamese(raw) ? raw : 'Mô hình này chưa được cấu hình (thiếu khóa hoặc chưa cài công cụ).'; break;
    case 'http': text = isVietnamese(raw) ? raw : 'Lỗi khi gọi mô hình (mạng hoặc dữ liệu trả về không đúng).'; break;
    case 'empty': text = 'Mô hình không trả về chữ nào.'; break;
    case 'blocked': text = 'Mô hình từ chối yêu cầu (nội dung bị chặn).'; break;
    case 'parse': text = 'Không đọc được câu trả lời của mô hình thành dàn ý, kể cả sau một lần thử lại. Câu trả lời cuối được giữ trong ô "Dán".'; break;
    case 'validation': { const c = num(/Chapter (\S+) failed validation twice/i); text = `${c ? 'Chương ' + c : 'Một chương'} không đạt kiểm tra hai lần liên tiếp. Các chương đã viết xong được giữ lại; câu trả lời cuối nằm trong ô "Dán".`; break; }
    case 'conflict': text = /outline/i.test(raw) && /saved|edited|changed/i.test(raw) && /model/i.test(raw) ? 'Dàn ý đã đổi trong lúc mô hình viết nên không bị ghi đè. Câu trả lời của mô hình được giữ trong ô "Dán".' : issueText({ code: '', message: raw }).text; break;
    case 'cancelled': text = 'Tác vụ đã bị hủy.'; break;
    case 'interrupted': text = 'Tác vụ bị gián đoạn vì máy chủ đã khởi động lại. Các chương đã viết xong được giữ lại; chạy lại để viết tiếp.'; break;
    default: text = isVietnamese(raw) ? raw : 'Tác vụ mô hình thất bại.';
  }
  return { text, detail: raw && raw !== text ? raw : '' };
}

// ---------------------------------------------------------------- validation issues
const w = (s) => (s ? s : '');
function earLimitsText(i) {
  const labels = { years_said: 'lượt đọc năm', people_named: 'người được nêu tên', steps_back: 'lần lùi về trước' };
  const counts = Object.entries(i.args || {}).map(([key, { count, limit }]) => `${count} ${labels[key]} (mục tiêu tối đa ${limit})`);
  return `Lời dẫn${i.code === 'case_ear_limits' ? ' về vụ việc' : ''} vượt mục tiêu dễ nghe với ${counts.join(', ')}.`;
}
const BUILD = {
  no_thesis: () => 'Câu hỏi chính (thesis) đang trống: hãy viết một câu hỏi mà video này trả lời.',
  no_chapters: () => 'Dàn ý chưa có chương nào.',
  duplicate_chapter: (i) => `Mã chương ${w(i.chapter) || '(trống)'} bị trống hoặc dùng hai lần.`,
  chapter_no_title: (i) => `Chương ${w(i.chapter)} chưa có tên.`,
  chapter_title_shrunk: (i) => `Tên chương ${w(i.chapter)} không vừa một dòng ở cỡ chữ của thẻ chương, nên thẻ sẽ hiện tên nhỏ hơn các chương khác. Hãy viết ngắn lại.`,
  chapter_title_dropped: (i) => `Tên chương ${w(i.chapter)} quá dài, thu nhỏ hết mức vẫn không vừa thẻ chương, nên thẻ sẽ không có tên. Hãy viết ngắn lại.`,
  chapter_no_budget: (i) => `Chương ${w(i.chapter)} chưa có ngân sách số từ.`,
  duplicate_fact: () => 'Hai dữ kiện đang dùng chung một mã.',
  fact_no_source: (i) => `Dữ kiện ${w(i.fact)} chưa dẫn đoạn nguồn nào.`,
  unknown_source_id: (i, r) => { const m = /cites (.+?),? (?:not in|which is not)/i.exec(r); return `Dữ kiện ${w(i.fact)} dẫn ${m ? m[1] : 'một mã'} không có trong tập sách.`; },
  /* worker dscript */
  source_excluded: (i) => i.level === 'error' ? `Dữ kiện ${w(i.fact)} có mọi nguồn đều đã bị bỏ.` : `Dữ kiện ${w(i.fact)} dẫn nguồn đã bị bỏ khỏi dự án.`,
  disputed_no_conflict: (i) => `Dữ kiện ${w(i.fact)} đang ghi là tranh cãi nhưng chưa mô tả chỗ mâu thuẫn.`,
  unknown_fact: (i, r) => { const f = (/\b(f\d+)\b/i.exec(r) || [])[1]; return i.beat ? `Dòng ${i.beat} dẫn dữ kiện ${f || ''} không có trong dàn ý.` : `${i.chapter ? 'Chương ' + i.chapter + ' dùng' : 'Có dòng dùng'} dữ kiện ${f || ''} không có trong bảng dữ kiện.`; },
  fact_unused: (i) => `Dữ kiện ${w(i.fact)} chưa chương nào dùng.`,
  no_hook_choice: () => 'Chưa chọn câu mở đầu.',
  budget_sum: (i, r) => { const m = /add up to (\d+) words; the target is (\d+)/i.exec(r); return m ? `Tổng ngân sách các chương là ${m[1]} từ, lệch so với mục tiêu ${m[2]} từ.` : 'Tổng ngân sách các chương lệch so với mục tiêu.'; },
  outline_missing: () => 'Chưa có dàn ý: lời dẫn được viết theo một dàn ý đã duyệt.',
  outline_not_approved: () => 'Dàn ý chưa duyệt. Hãy duyệt dàn ý trước khi duyệt lời dẫn.',
  outline_stale: () => 'Dàn ý đã đổi sau khi được duyệt. Hãy duyệt lại dàn ý.',
  chapter_missing: (i) => `Lời dẫn còn thiếu chương ${w(i.chapter)}.`,
  chapter_order: () => 'Các chương của lời dẫn xếp khác thứ tự trong dàn ý. Bấm "Sắp xếp theo dàn ý".',
  empty_chapter: (i) => `Chương ${w(i.chapter)} chưa có chữ nào trong lời dẫn.`,
  unknown_chapter: (i) => `Chương ${w(i.chapter)} có trong lời dẫn nhưng không có trong dàn ý.`,
  empty_beat: (i) => `Dòng ${w(i.beat)}${i.chapter ? ' (chương ' + i.chapter + ')' : ''} đang trống.`,
  markup_in_text: (i, r) => { const m = /has (.+?) in its text/i.exec(r); return `Dòng ${w(i.beat)} có ký hiệu${m ? ' ' + m[1] : ''} trong lời đọc; lời đọc chỉ gồm chữ để đọc.`; },
  spoken_chars: (i) => `Dòng ${w(i.beat)} có dấu câu mà giọng đọc không ngắt được (; : ( ) hoặc gạch ngang). Dùng dấu phẩy và dấu chấm.`,
  beat_too_long: (i, r) => { const m = /has (\d+) words/i.exec(r); return `Dòng ${w(i.beat)} dài ${m ? m[1] + ' từ' : 'quá'} (trên 90), nên tách ra.`; },
  /* worker dscript */
  borrowed_picture_returns: (i) => `Hình mượn ${i.args?.picture} hiện ${i.args?.count} lượt. Chọn hình khác hoặc chiếu chi tiết mà lời dẫn đang nói tới.`,
  wanted_same_source_picture: (i) => `Hai yêu cầu ${i.args?.previous} và ${i.args?.want} cùng chọn một hình cho cùng chủ thể. Hãy chọn hình khác.`,
  case_ear_limits: earLimitsText,
  ear_limits: earLimitsText,
  long_sentence: (i, r) => { const m = /with (\d+) words/i.exec(r), lim = /more than (\d+)/i.exec(r); return `Dòng ${w(i.beat)} có câu dài ${m ? m[1] + ' từ' : 'quá'} (trên ${lim ? lim[1] : 25} từ); nên tách ra.`; },
  no_show: (i) => `Dòng ${w(i.beat)} chưa có gợi ý hình sẽ hiện.`,
  words_under: (i, r) => { const m = /Only (\d+) words, under 70% of the target (\d+)/i.exec(r); return m ? `Mới có ${m[1]} từ, dưới 70% mục tiêu ${m[2]} từ.` : 'Lời dẫn quá ngắn so với mục tiêu.'; },
  words_off_target: (i, r) => { const m = /(\d+) words; the target is (\d+)/i.exec(r); return m ? `Có ${m[1]} từ, mục tiêu ${m[2]} từ (lệch hơn 20%).` : 'Số từ lệch mục tiêu quá 20%.'; },
  chapter_off_budget: (i, r) => { const m = /has (\d+) words; its budget is (\d+)/i.exec(r), k = /outside (\d+) to (\d+)/i.exec(r); return m ? `Chương ${w(i.chapter)} có ${m[1]} từ, ngân sách ${m[2]} từ (${k ? `ngoài khoảng ${k[1]} đến ${k[2]} từ` : 'lệch hơn 20%'}).` : `Chương ${w(i.chapter)} lệch ngân sách quá 20%.`; },
  length: (i, r) => { const m = /(\d+) words, about ([\d.]+) minutes at ([\d.]+)/i.exec(r); return m ? `${m[1]} từ, khoảng ${m[2]} phút ở ${m[3]} từ/giây.` : 'Độ dài lời dẫn.'; },
  /* worker dscript */
  sentence_median: (i, r) => { const m = /Median sentence length: ([\d.]+) words/i.exec(r); return `Độ dài câu trung vị của kịch bản: ${m ? m[1] + ' từ' : 'đạt yêu cầu'}.`; },
  source_share: (i, r) => `Phần đoạn nguồn đứng sau các dữ kiện đã dùng: ${(/facts: (.+?)\.?$/i.exec(r) || [])[1] || ''}.`,
  overlap: (i, r) => { const m = /(\d+%)/.exec(r); return `${m ? m[1] : 'Một phần'} số từ nằm trong các đoạn chép từ 8 từ trở lên từ nguồn (chỉ để biết).`; },
  // paste (parse) issues
  chapter_by_position: (i, r) => { const m = /heading "(.*)" was matched to (\S+)/i.exec(r); return m ? `Tiêu đề chương "${m[1]}" được ghép với ${m[2]} theo vị trí.` : 'Một tiêu đề chương được ghép theo vị trí.'; },
  chapter_twice: (i) => `Chương ${w(i.chapter)} xuất hiện hai lần trong văn bản; các đoạn đã được nối lại.`,
  meta_orphan: () => 'Có dòng ">>" không đi kèm đoạn nào phía trên; đã bỏ qua.',
  no_chapter_lines: () => 'Văn bản không có dòng tiêu đề chương; tất cả đoạn được đặt vào cùng một chương.',
  preamble_dropped: (i, r) => { const m = /(\d+) paragraph/i.exec(r); return `${m ? m[1] + ' đoạn' : 'Một số đoạn'} trước dòng chương đầu tiên đã bị bỏ vì là lời bình.`; },
  chapter_empty: (i) => `Chương ${w(i.chapter)} chưa có đoạn nào.`,
  budget_defaulted: (i, r) => { const m = /set to (\d+)/i.exec(r); return `Chương ${w(i.chapter)} chưa có ngân sách; đặt tạm ${m ? m[1] : ''} từ.`; },
  no_facts: () => 'Dàn ý không có bảng dữ kiện.',
  hook_defaulted: (i, r) => { const m = /; (\S+) was chosen/i.exec(r); return `Không có câu mở được chọn hợp lệ; tự chọn ${m ? m[1] : 'câu đầu'}.`; },
};
const GATES = [[/There is no outline/i, 'outline_missing'], [/not approved/i, 'outline_not_approved'], [/Stale outline approval|changed after it was approved/i, 'outline_stale']];

/** A storyboard issue: it points into the storyboard document (shots, assets, canvas...) or came from the storyboard checks. */
const SB_PATH = /^(shots\b|assets\b|canvas\b|end\b|audio\b|schema\b|approvals\b|project\b|title\b|style\b|regions\b|overlays\b)|^$/;
const isStoryboardIssue = (i) => !!i && (!!i.shot || (typeof i.path === 'string' && SB_PATH.test(i.path) && !i.chapter && !i.beat && !i.fact));

/** Vietnamese sentence for a validation issue. `detail` holds the server's English text when no builder knows the code. */
export function issueText(issue) {
  const raw = String(issue?.message || '');
  let code = issue?.code;
  if (!code || !BUILD[code]) { const g = GATES.find(([re]) => re.test(raw)); if (g) code = g[1]; }
  const fn = BUILD[code];
  if (fn) { try { return { text: fn(issue || {}, raw), detail: raw }; } catch { /* fall through */ } }
  if (isStoryboardIssue(issue)) return storyboardIssueText(issue);       // sbissues.js: by code, else by the shape of the message
  if (isVietnamese(raw)) return { text: raw, detail: '' };
  return { text: 'Có một lưu ý về nội dung mà ứng dụng chưa dịch được. Xem "chi tiết".', detail: raw, generic: true };
}

// ---------------------------------------------------------------- a pasted text that could not be read
/** Vietnamese reason why the paste (outline or script) was refused; takes the server's `error` text (first line is enough). */
export function parseFailText(errorText) {
  const first = String(errorText || '').split('\n')[0];
  const what = /outline/i.test(first) ? 'dàn ý' : 'lời dẫn';
  let m;
  if (/The text is empty/i.test(first)) return `Không đọc được ${what}: văn bản trống.`;
  if (/No narration paragraphs were found/i.test(first)) return 'Không đọc được lời dẫn: không thấy đoạn lời dẫn nào.';
  if ((m = /no chapter lines.*outline has (\d+) chapters/i.exec(first))) return `Không đọc được lời dẫn: văn bản không có dòng tiêu đề chương (## c01 TÊN CHƯƠNG), mà dàn ý có ${m[1]} chương.`;
  if (/match no chapter of the outline/i.test(first)) return `Không đọc được lời dẫn: có tiêu đề chương không khớp chương nào của dàn ý${(/:\s*(.+?)\.?$/.exec(first) || [])[1] ? ' (' + /:\s*(.+?)\.?$/.exec(first)[1] + ')' : ''}.`;
  if (/no narration paragraphs follow/i.test(first)) return 'Không đọc được lời dẫn: có dòng tiêu đề chương nhưng không có đoạn nào theo sau.';
  if (/No chapters were found/i.test(first)) return 'Không đọc được dàn ý: không thấy chương nào (mỗi chương bắt đầu bằng một dòng như: ## c01 MỞ ĐẦU).';
  if (isVietnamese(first)) return first;
  return `Không đọc được ${what} từ văn bản đã dán.`;
}

// ---------------------------------------------------------------- licence of an image
/** Vietnamese reason why the licence gate refused an image (the server's `licence_reason`). */
export function licenceText(raw) {
  const s = String(raw || ''), name = (/licen[cs]e '(.*?)'/i.exec(s) || [])[1];
  const q = name ? ` "${name}"` : '';
  let text;
  if (/licence is missing/i.test(s)) text = 'Hình này không ghi giấy phép. Vẫn dùng được; hãy ghi nguồn khi đăng.';
  else if (/non-commercial/i.test(s)) text = `Giấy phép${q} không cho dùng thương mại. Vẫn nhập được; hãy tự cân nhắc khi đăng.`;
  else if (/no-derivatives/i.test(s)) text = `Giấy phép${q} cấm sửa đổi. Vẫn nhập được; hãy tự cân nhắc khi đăng.`;
  else if (/not public domain/i.test(s)) text = 'Tác phẩm này không thuộc phạm vi công cộng. Vẫn nhập được; hãy tự cân nhắc khi đăng.';
  else if (/allow-list/i.test(s)) text = `Giấy phép${q} chưa nằm trong danh sách ưu tiên (điều khoản hạn chế hoặc không rõ). Vẫn dùng được.`;
  else text = isVietnamese(s) ? s : 'Giấy phép của hình này có hạn chế. Vẫn dùng được.';
  return { text, detail: s !== text ? s : '' };
}

// ---------------------------------------------------------------- a failed preview clip (job of /preview)
/** Vietnamese reason why a preview job failed. `job.error` is the server's text. */
export function jobFailText(job) {
  const raw = String(job?.error || '');
  if (job?.error_code === 'render_failed') return { text: renderFailText(job), detail: '' };
  const d = describeHttp(422, { detail: raw });
  if (d.text === BY_STATUS[422] || !raw) return { text: 'Máy chủ không dựng được clip này.', detail: raw };
  return d;
}

/** The same sentence for the same place is shown once with a count (keys of one camera that cannot be told apart). */
export function groupIssues(list) {
  const seen = new Map(), out = [];
  for (const i of list) {
    const k = i.level + '|' + issueText(i).text;
    if (seen.has(k)) seen.get(k).n++; else { const g = { issue: i, n: 1 }; seen.set(k, g); out.push(g); }
  }
  return out;
}

// ---- c2box: the prompt box on typed operations. A turn the server refused twice carries the code of the last refusal (the operations' own codes,
// `STAGE_CODES.ops`); the box asks `boxErrorText` for a sentence for ANY error of its routes (step 5 and step 4), never a code.
Object.assign(STAGE_CODES.draft, {
  spec_invalid: 'Agent trả lời sai dạng nên chưa đổi gì. Thử gửi lại yêu cầu.',
  invalid_field: 'Agent đưa ra một cách sửa không hợp lệ nên chưa đổi gì. Thử gửi lại yêu cầu.',
  invalid_request: 'Yêu cầu gửi lên không hợp lệ. Tải lại trang rồi thử lại.',
  turn_not_found: 'Không tìm thấy lần sửa này (có thể lịch sử đã bị xóa).',
  validation_failed: 'Cách sửa này làm dữ liệu có lỗi nên chưa đổi gì. Thử nói lại yêu cầu theo cách khác.',
  edit_running: 'Đang có một yêu cầu sửa chạy nên chưa xóa được lịch sử. Hãy dừng nó trước.',
  timing_unusable: 'Không đọc được tệp thời điểm từng từ của dự án. Làm lại bước "Giọng đọc".',
  agent_job_running: AGENT_JOB_RUNNING,                                                            // worker join2
  turn_not_escalated: TURN_NOT_ESCALATED,
});
/** One Vietnamese sentence for an error of a prompt box route or of a turn it made: the draft table, then the operations' table, then the rest. */
export function boxErrorText(e) {
  const code = e?.body && typeof e.body === 'object' ? e.body.code : null;
  const t = typeof code === 'string' ? STAGE_CODES.draft[code] || STAGE_CODES.ops[code] || LONGJOB_CODES[code] : null;
  return t ? { text: t, detail: '' } : describeError(e);
}

/* worker fixscript: the sentences of the new checks of the script step (the outline's and the narration's). issueText() reads BUILD, so they are added to it here. */
export const FIXSCRIPT_ISSUES = {
  source_author_named: (i) => `Dòng ${w(i.beat)} nêu tên tác giả sách nguồn${Array.isArray(i.names) && i.names.length ? ' (' + i.names.join(', ') + ')' : ''}. Người xem chưa nghe tên các cuốn sách này: hãy kể bằng giọng người dẫn, đừng nhắc tên người viết.`,
  source_talk: (i) => `Dòng ${w(i.beat)} nói về chính các sách hoặc đoạn nguồn${Array.isArray(i.found) && i.found.length ? ' ("' + i.found.join('", "') + '")' : ''}, hoặc có lời nhắn dành cho chủ kênh. Lời dẫn không nói về nguồn: hãy kể thành hai cách đọc cùng một vật.`,
  fact_for_owner: (i) => `Dữ kiện ${w(i.fact)} có lời nhắn hoặc lời dặn dành cho người duyệt${Array.isArray(i.found) && i.found.length ? ' ("' + i.found.join('", "') + '")' : ''}. Lời dẫn được viết từ dữ kiện nên có thể đọc to nó: hãy xóa câu ấy khỏi dữ kiện.`,
  outline_note: (i, r) => `Ghi chú của mô hình cho bạn: ${String(r || '').replace(/^Note for the owner:\s*/i, '')}`,
  outline_left_out: (i) => `Dàn ý bỏ qua: ${w(i.thing)}${Array.isArray(i.sources) && i.sources.length ? ' (' + i.sources.join(', ') + ')' : ''}${i.reason ? '. Lý do: ' + String(i.reason).replace(/[.\s]+$/, '') : ''}. Nếu muốn giữ, hãy ghi vào ghi chú cho mô hình rồi tạo lại dàn ý.`,
};
Object.assign(BUILD, FIXSCRIPT_ISSUES);

// ---- fixdraft (2026-11-19): the sentences of the checks of bti/engine/viewchecks.py (what a viewer would see) and of the owner's note of the draft.
// An issue of these codes carries its numbers in `args`; the sentence says what is wrong and what to do, in plain words, with the shot's id (the page
// links the sentence to the shot). `FIXDRAFT_CODES` lists the codes: a unit test compares it with ISSUE_CODES.
const fdVn = (x, d = 1) => (x == null || Number.isNaN(Number(x)) ? '' : String(Math.round(Number(x) * 10 ** d) / 10 ** d).replace('.', ','));
const fdShot = (a) => (a && a.shot ? `Cảnh ${a.shot}` : 'Một cảnh');
const fdWorst = (list) => (Array.isArray(list) ? list.slice(0, 3).map((x) => `${x.shot} (${fdVn(x.seconds)} giây)`).join(', ') : '');
export const FIXDRAFT_SENTENCES = {
  shot_short: (i) => { const a = i.args || {}; return `${fdShot(a)} chỉ dài ${fdVn(a.got, 2)} giây, ngắn hơn ${fdVn(a.min)} giây nên sẽ nhấp nháy. Gộp nó vào cảnh trước hoặc dời điểm cắt ra sau.`; },
  upright_whole_share: (i) => { const a = i.args || {}; return `Bức tranh chính hiện nhỏ giữa hai dải đen trong ${fdVn(Number(a.share) * 100, 0)}% video (${fdVn(a.seconds, 0)} giây, ${a.count ?? '?'} cảnh; mức cho phép là ${fdVn(Number(a.limit) * 100, 0)}%). Chỉ giữ cả bức ở cuối cảnh mở đầu, ở một đầu chương và ở cảnh cuối; các cảnh còn lại cho tranh lấp đầy màn hình.${a.worst ? ` Nặng nhất: ${fdWorst(a.worst)}.` : ''}`; },
  highlight_off_frame: (i) => { const a = i.args || {}; return `${fdShot(a)}: vùng sáng "${a.region ?? ''}" nằm sát mép hoặc ngoài khung hình lúc giây ${fdVn(a.at)}, nên cả hình tối đi mà không sáng chỗ nào. Chỉnh máy quay cho chỗ đó nằm trong khung hình suốt lúc rọi sáng, hoặc bỏ lớp rọi sáng.`; },
  highlight_too_dark: (i) => { const a = i.args || {}; return `${fdShot(a)}: lớp rọi sáng vùng "${a.region ?? ''}" làm cả khung hình gần như đen (độ sáng trung bình ${fdVn(a.luma, 0)}, thấp hơn mức ${fdVn(a.min, 0)}). Bỏ lớp rọi sáng nếu máy quay đã gần sát chủ thể; nếu không thì nâng độ sáng của phần còn lại lên khoảng ${a.floor_needed != null ? fdVn(a.floor_needed, 2) : '0,6'}.`; },
  caption_placeholder: (i) => { const a = i.args || {}; return a.kind === 'metadata'
    ? `${fdShot(a)}: dòng chữ nhỏ "${a.text ?? ''}" chỉ là tên tác giả và năm lấy từ tệp hình, không liên quan đến dòng chữ chính. Xóa nó, hoặc thay bằng chữ lấy từ lời dẫn.`
    : `${fdShot(a)}: dòng chữ "${a.text ?? ''}" là chữ giữ chỗ hoặc lời nhắn cho người đọc, không nên hiện lên hình. Xóa nó, hoặc thay bằng chữ lấy từ lời dẫn hay tên của chính bức hình.`; },
  caption_repeats: (i) => { const a = i.args || {}; return `${fdShot(a)}: dòng chữ "${a.text ?? ''}" nói "${a.repeated ?? ''}" hai lần liền. Chỉ để một lần.`; },
  text_not_in_narration: (i) => { const a = i.args || {}; return a.param === 'sea_names'
    ? `${fdShot(a)}: bản đồ đang vẽ tên các vùng biển nhưng lời dẫn không nhắc biển nào. Tắt tên biển.`
    : `${fdShot(a)}: trên hình có "${a.text ?? ''}" nhưng lời dẫn không nói ${(a.missing || []).slice(0, 3).map((m) => `"${m}"`).join(', ')}. Chỉ hiện điều lời dẫn nói; để trống còn hơn đoán.`; },
  asset_not_in_lines: (i) => { const a = i.args || {}; return `Hình "${a.title ?? a.asset ?? ''}" đang được dùng ở ${a.count ?? '?'} cảnh (${(a.shots || []).slice(0, 4).join(', ')}) nhưng không dòng lời dẫn nào chọn nó. Thay bằng hình đã chọn cho dòng đó hoặc bằng bức tranh chính.`; },
  explainer_early: (i) => { const a = i.args || {}; return `${fdShot(a)} là sơ đồ nền riêng từ giây ${fdVn(a.start, 0)} đến giây ${fdVn(a.end, 0)}: bức tranh biến mất ngay lúc người xem vừa vào. Nói các mốc thời gian bằng chữ số lớn đặt ngay trên tranh, và dời sơ đồ sang chương sau.`; },
};
export const FIXDRAFT_CODES = Object.keys(FIXDRAFT_SENTENCES);
Object.assign(BUILD, FIXDRAFT_SENTENCES);
Object.assign(STAGE_CODES.draft, {
  draft_note_too_long: 'Ghi chú cho bản nháp quá dài (tối đa 600 ký tự). Hãy rút gọn rồi dựng lại.',
  draft_note_invalid: 'Ghi chú cho bản nháp phải là chữ. Hãy gõ lại rồi dựng lại.',
});

// ---- worker introflow (2026-11-20): the silences before the first word and before the channel name, the video's title under the channel name, and
// "Khớp lại với giọng đọc" (the cards, the channel-name beat and the end of the video must sit where the voice puts them). The sentences are added to the
// stage tables the pages read and to the table `describeHttp` reads, so that every page that shows an error shows these in plain words.
export const INTROFLOW_SENTENCES = {
  bad_lead: 'Khoảng lặng trước lời đầu tiên phải từ 0,2 đến 15 giây.',
  bad_title: 'Khoảng lặng dành cho tên kênh phải từ 3 đến 30 giây.',
  video_title_invalid: 'Tựa video phải là chữ, một dòng.',
  video_title_too_long: 'Tựa video quá dài. Giữ trong một dòng, tối đa 90 ký tự.',
  storyboard_off_voice: 'Giọng đọc đã được làm lại nên thẻ chương, tên kênh hoặc điểm cuối của storyboard đang lệch. Bấm "Khớp lại với giọng đọc" ở bước Dựng hình rồi làm tiếp.',
};
Object.assign(STAGE_CODES.voice, { bad_lead: INTROFLOW_SENTENCES.bad_lead, bad_title: INTROFLOW_SENTENCES.bad_title });
Object.assign(STAGE_CODES.draft, { video_title_invalid: INTROFLOW_SENTENCES.video_title_invalid, video_title_too_long: INTROFLOW_SENTENCES.video_title_too_long,
  storyboard_off_voice: INTROFLOW_SENTENCES.storyboard_off_voice });
Object.assign(STAGE_CODES.export, { storyboard_off_voice: INTROFLOW_SENTENCES.storyboard_off_voice });
for (const [k, v] of Object.entries(INTROFLOW_SENTENCES)) BY_CODE_HTTP[k] = () => v;
// ---- websearch: the refusals of the web search of the automatic choice of pictures and of importing a picture found on a web page
Object.assign(STAGE_CODES.picks, {
  web_off: 'Bật "Cho phép tìm trên web bằng You.com" ở Cài đặt để agent tìm thêm hình trên web.',
  web_no_key: 'Chưa có khóa You.com trên máy chủ nên chưa tìm được trên web.',
  not_an_image: 'Địa chỉ này không trả về ảnh dùng được (không phải ảnh, hoặc là ảnh vector).',
  unsafe_url: 'Địa chỉ ảnh này không được tải về (không phải địa chỉ công khai trên mạng).',
});


// ---- worker titlestep (2026-11-20): the video's title (bti/title/, bti/editor/title_api.py). The sentences are a stage table the title box reads and are added to the
// table `describeHttp` reads, so that every page that shows an error shows these in plain words. The failures of the agent itself (not installed, not signed in, a quota)
// are the other stages' own sentences (STAGE_CODES.draft / LONGJOB_CODES).
export const TITLESTEP_SENTENCES = {
  title_invalid: 'Tựa video không được để trống.',
  title_not_one_line: 'Tựa video chỉ có một dòng: bỏ chỗ xuống dòng.',
  title_too_long: 'Tựa video dài quá 60 ký tự (dài hơn bị cắt trên điện thoại và không vừa một dòng trên hình). Hãy rút gọn.',
  title_option_unknown: 'Không có tựa số này trong danh sách agent đề xuất.',
  title_choice_needed: 'Hãy chọn một tựa trong danh sách, hoặc gõ tựa của bạn.',
  title_note_too_long: 'Lời nhắn cho tựa video quá dài (tối đa 600 ký tự). Hãy rút gọn rồi thử lại.',
  title_note_invalid: 'Lời nhắn cho tựa video phải là chữ. Hãy gõ lại rồi thử lại.',
  title_no_output: 'Agent không viết được tệp tựa video dùng được, kể cả sau một lần nhắc sửa. Chạy lại, hoặc chọn agent khác.',
  title_limit: 'Agent đã dùng hết giới hạn của một lần chạy mà chưa có tựa video dùng được. Chạy lại để làm tiếp.',
  title_tampered: 'Agent đã thay đổi tệp ngoài thư mục làm việc của nó. Kết quả bị bỏ; hãy kiểm tra dự án rồi chạy lại.',
  narration_not_approved: 'Lời dẫn chưa được duyệt (hoặc đã đổi sau khi duyệt). Duyệt lời dẫn ở bước Kịch bản trước.',
  stale_revision: 'Tựa video đã đổi ở nơi khác (tab khác hoặc việc nền). Hãy tải lại phần này rồi làm lại.',
};
STAGE_CODES.title = { ...TITLESTEP_SENTENCES, agent_job_running: AGENT_JOB_RUNNING, longjob_running: 'Agent đang viết tựa cho dự án này rồi. Chờ nó xong hoặc bấm "Dừng".' };
for (const k of Object.keys(TITLESTEP_SENTENCES)) if (k !== 'narration_not_approved' && k !== 'stale_revision') BY_CODE_HTTP[k] = () => TITLESTEP_SENTENCES[k];
for (const k of ['agy_missing', 'agy_config', 'agy_auth', 'agy_rate_limit', 'agy_model', 'agy_error', 'agy_no_result', 'agy_timeout', 'claude_missing', 'claude_auth', 'claude_rate_limit', 'claude_model',
  'claude_config', 'claude_outdated', 'claude_error', 'claude_no_result', 'claude_timeout',
  'codex_missing', 'codex_auth', 'codex_rate_limit', 'codex_model', 'codex_config', 'codex_error', 'codex_no_result', 'codex_timeout', 'real_models_off']) if (STAGE_CODES.draft[k]) STAGE_CODES.title[k] = STAGE_CODES.draft[k];      // the agent's own failures: the draft's sentences

// ---- worker catalogue (2026-11-20): the sentences of the four checks of what the `kinds` of a line call for (bti/engine/viewchecks.py `CATALOGUE_ISSUES`). A check is silent on a
// line that has no `kinds`. The sentences use the plain names of the devices, never a technique id. They are added to BUILD like the fixdraft ones; `CATALOGUE_CODES` lists them.
const catDevice = { 'MAP-01': 'bản đồ', 'TIME-01': 'trục thời gian', 'NUM-01': 'con số lớn', 'DOC-01': 'dòng chữ được rọi sáng', 'AN-03': 'các đường phối cảnh', 'AN-06': 'lưới và hình khối',
  'TREE-01': 'sơ đồ quan hệ', 'LAY-01': 'hai khung cạnh nhau', 'X-CMP-01': 'khung so sánh', 'KEY-01': 'bảng nhãn' };
const catNeeds = { journey: 'nói về một chuyến đi hoặc mối liên hệ giữa hai nơi trở lên', dates: 'kể từ ba mốc thời gian trở lên', figure: 'lấy một con số làm ý chính',
  inscription: 'đọc dòng chữ viết trên tranh', construction: 'giải thích cách bức tranh được dựng', relations: 'nối từ ba người trở lên với nhau',
  compare: 'so sánh bức tranh với một tác phẩm khác' };
const catItems = { places: 'địa điểm', items: 'mốc', labels: 'nhãn', nodes: 'người' };
const catAdvice = { 'MAP-01': 'Chỉ có một nơi thì hãy cho xem hình của nơi đó thay vì bản đồ.', 'TIME-01': 'Một hai mốc thì nói bằng chữ số lớn đặt trên tranh, hoặc bỏ.',
  'KEY-01': 'Một hai bộ phận thì dùng nhãn một dòng cho từng bộ phận.', 'TREE-01': 'Chỉ hai người thì để lời dẫn tự nói.' };
const catName = (t) => catDevice[t] || 'hiệu ứng này';
export const CATALOGUE_SENTENCES = {
  device_wrong_kind: (i) => { const a = i.args || {}; const need = (a.needs || []).map((k) => catNeeds[k]).filter(Boolean).join(' hoặc ');
    return `${fdShot(a)}: ${catName(a.technique)} không hợp với câu này (dòng ${(a.beats || []).slice(0, 3).join(', ')}). Nó chỉ dành cho câu ${need || 'thuộc đúng loại của nó'}. Bỏ nó đi, giữ hình mà bước Chọn hình đã chọn và cho máy quay chuyển động.`; },
  device_too_little: (i) => { const a = i.args || {};
    return `${fdShot(a)}: ${catName(a.technique)} chỉ có ${a.count ?? '?'} ${catItems[a.items] || 'mục'}, cần ít nhất ${a.min ?? '?'}. ${catAdvice[a.technique] || 'Bỏ nó đi.'}`; },
  figure_on_wrong_picture: (i) => { const a = i.args || {};
    return `${fdShot(a)}: con số lớn đang nằm trên hình "${a.asset ?? ''}", trong khi dòng ${(a.beats || []).slice(0, 3).join(', ')} đã có hình của chính thứ được đếm. Đặt con số lên hình đó, không đặt lên bức tranh.`; },
  outside_on_painting: (i) => { const a = i.args || {};
    return `Dòng ${a.beat ?? '?'} nói về thứ không có trong tranh và đã có hình của nó, nhưng hình ấy chỉ hiện ${fdVn(a.seconds)} trong ${fdVn(a.beat_seconds)} giây của dòng (${fdVn(Number(a.share) * 100, 0)}%). Cho hình ấy hiện suốt phần lớn dòng, từ cảnh đầu của dòng, thay vì bức tranh.`; },
  outside_picture_small: (i) => { const a = i.args || {};
    return `${fdShot(a)}: hình "${a.asset ?? ''}" đang hiện nhỏ, chỉ ${fdVn(Number(a.share) * 100, 0)}% cỡ vừa khung, nên nằm lọt thỏm giữa hai dải đen. Cho hình hiện đúng cỡ vừa khung (bỏ cách chỉnh máy quay); hình nhỏ dưới 1000 px thì không phóng quá gấp đôi.`; },
};
export const CATALOGUE_CODES = Object.keys(CATALOGUE_SENTENCES);
Object.assign(BUILD, CATALOGUE_SENTENCES);

// ---- worker fixes4 (2026-11-20): `picks.retry_missing` (bti/picks/auto/retry.py): the sentences of its two refusals. The other codes it can answer with are the picks job's own (`agent_job_running`, `busy`).
Object.assign(STAGE_CODES.picks, {
  retry_nothing_to_do: 'Không có dòng nào đang thiếu hình vì nguồn giới hạn lượt tải.',
  retry_no_files: 'Các tệp của lần chạy trước (kế hoạch, kết quả tìm, lựa chọn) không còn trong dự án. Hãy cho agent chọn hình lại các dòng này.',
});

// ---- worker fixes4 (2026-11-20): `outside_on_painting` needs the picture for 45% of a line (25% of a line that does two things) and for 3.5 seconds at the least (bti/engine/viewchecks.py
// `outside_needed`): the sentence says what the line needs (`args.limit`, `args.min_seconds`) and no longer asks for "most of the line".
CATALOGUE_SENTENCES.outside_on_painting = (i) => { const a = i.args || {};
  const lim = Number(a.limit), secs = Number(a.min_seconds);
  const need = Number.isFinite(lim) && lim > 0 ? ` Cần ít nhất ${fdVn(lim * 100, 0)}% của dòng${Number.isFinite(secs) && secs > 0 ? ` và ít nhất ${fdVn(secs)} giây` : ''}.` : '';
  return `Dòng ${a.beat ?? '?'} nói về thứ không có trong tranh và đã có hình của nó, nhưng hình ấy chỉ hiện ${fdVn(a.seconds)} trong ${fdVn(a.beat_seconds)} giây của dòng (${fdVn(Number(a.share) * 100, 0)}%).${need} Cho hình ấy hiện lâu hơn, thay vì bức tranh.`; };
Object.assign(BUILD, CATALOGUE_SENTENCES);

// ---- worker fixes4 (2026-11-20): `technique_not_offered` (bti/ops/sb_ops.py `_tech`): an agent's batch named a technique that is hidden from models (a person's batch may use any).
Object.assign(STAGE_CODES.ops, {
  technique_not_offered: 'Kỹ thuật này không dành cho yêu cầu do agent viết: có một kỹ thuật khác thay cho nó. Chọn kỹ thuật được đề nghị, hoặc tự đổi trên trang.',
});
// ---- worker panelbox (2026-11-20): the check `frame_off_painting` (bti/engine/viewchecks.py): a camera key of a shot on the main painting shows more than 1% of its frame outside the painted
// area of the picture (the black ground round a museum photograph of a panel). The sentence names the shot and the share, and says what to do. Added to BUILD like the two blocks above.
export const PANELBOX_SENTENCES = {
  frame_off_painting: (i) => { const a = i.args || {}; const pct = fdVn(Number(a.share) * 100, 0);
    return `${fdShot(a)}: máy quay trượt ra ngoài mặt tranh, ${pct ? `${pct}% khung hình` : 'một phần khung hình'} là nền đen quanh ảnh chụp, hiện thành một dải ở mép khung. Dời tâm máy quay vào trong mặt tranh hoặc phóng to hơn; chỉ cảnh cho thấy cả bức mới được để lộ nền.`; },
};
export const PANELBOX_CODES = Object.keys(PANELBOX_SENTENCES);
Object.assign(BUILD, PANELBOX_SENTENCES);

// ---- worker pointfix: viewer warnings for pointing and reading.
export const POINTFIX_SENTENCES = {
  small_detail_not_lit: (i) => { const a = i.args || {}; return `Dòng ${a.beat ?? '?'} nói đến chi tiết nhỏ ở cảnh ${a.shot ?? '?'} nhưng chưa chỉ rõ vị trí. Hãy rọi sáng chi tiết đó.`; },
  highlight_nothing_to_dim: (i) => { const a = i.args || {}; return `${fdShot(a)}: vùng sáng chiếm quá nhiều khung hình. Hãy cho máy quay lùi rộng hơn hoặc chọn vùng nhỏ hơn.`; },
  text_too_brief: (i) => { const a = i.args || {}; return `${fdShot(a)}: chữ “${a.text ?? ''}” chỉ hiện rõ ${fdVn(a.seconds)} giây, cần ${fdVn(a.needed)} giây. Hãy cho cảnh hoặc chữ bắt đầu sớm hơn, hoặc bỏ chữ.`; },
};
export const POINTFIX_CODES = Object.keys(POINTFIX_SENTENCES);
Object.assign(BUILD, POINTFIX_SENTENCES);

// ---- worker pointfix: keep a named detail lit while brightening its surroundings.
FIXDRAFT_SENTENCES.highlight_too_dark = (i) => { const a = i.args || {}; return `${fdShot(a)}: lớp rọi sáng vùng "${a.region ?? ''}" làm cả khung hình gần như đen (độ sáng ${fdVn(a.luma, 0)}, dưới mức ${fdVn(a.min, 0)}). Nâng độ sáng phần còn lại lên khoảng ${a.floor_needed != null ? fdVn(a.floor_needed, 2) : '0,6'}; nếu cần, cho máy quay lùi rộng hơn hoặc chọn vùng nhỏ hơn.`; };
Object.assign(BUILD, FIXDRAFT_SENTENCES);

// ---- worker pointfix: keep the pointer visible for the whole highlight.
FIXDRAFT_SENTENCES.highlight_off_frame = (i) => { const a = i.args || {}; return `${fdShot(a)}: vùng sáng "${a.region ?? ''}" nằm sát mép hoặc ngoài khung hình lúc giây ${fdVn(a.at)}. Chỉnh máy quay để chi tiết nằm trong khung suốt lúc rọi sáng, hoặc chọn vùng nhỏ hơn.`; };
Object.assign(BUILD, FIXDRAFT_SENTENCES);

// ---- worker pointfix: a draft shot cannot fit the minimum spotlight window.
BUILD.highlight_short_shot = () => 'Cảnh quá ngắn để rọi sáng ít nhất 2,5 giây rồi tắt dần. Hãy bắt đầu cảnh sớm hơn hoặc gộp với cảnh khác.';

// ---- worker tightbox (2026-11-21): `picks.tighten` (bti/picks/auto/tighten_job.py) refusal sentence matching texts.VI & PartError codes
Object.assign(STAGE_CODES.picks, {
  tighten_nothing_to_do: 'Mọi vùng chi tiết trên tranh chính đều đã được đo khung khít (hoặc tranh chính chưa có vùng nào).',
  write_refused: 'Tài liệu chọn hình không chấp nhận thay đổi vừa ghi. Hãy tải lại dự án rồi thử lại.',
});
BY_CODE_HTTP.tighten_nothing_to_do = () => STAGE_CODES.picks.tighten_nothing_to_do;

// ---- worker boxcam (2026-11-21): viewer checks for region framing and arrival timing.
export const BOXCAM_SENTENCES = {
  camera_off_region: (i) => { const a = i.args || {}; return `${fdShot(a)}: đến cuối cảnh, vùng "${a.region ?? ''}" vẫn bị cắt mép ngoài khung hình. Hãy gắn đúng tên vùng cho cảnh hoặc đo lại vùng cho sát vật thể.`; },
  thing_arrives_late: (i) => { const a = i.args || {}; return `${fdShot(a)}: vùng "${a.region ?? ''}" chỉ nằm trọn trong khung ${fdVn(a.seconds, 1)} giây trong ${fdVn(a.shot_seconds, 1)} giây. Hãy xuất phát từ điểm gần hơn, kéo dài cảnh, hoặc tách bớt chuyển động.`; },
};
export const BOXCAM_CODES = Object.keys(BOXCAM_SENTENCES);
Object.assign(BUILD, BOXCAM_SENTENCES);

// ---- worker partexport (2026-11-21): incremental ~60 s export parts are reused after small storyboard edits
STAGE_CODES.export.approval_stale = 'Storyboard đã đổi sau khi duyệt. Mở bước "Dựng hình" và duyệt lại; khi xuất lại, chỉ các đoạn bị đổi mới phải dựng lại.';

// ---- worker namefirst: first presentation of a named figure.
export const NAMEFIRST_SENTENCES = {
  name_not_shown: (i) => { const a = i.args || {}; return `Đoạn ${a.beat ?? "?"}, cảnh ${a.shot ?? "?"}: chưa hiện tên “${a.name ?? ""}” khi giới thiệu người này.`; },
};
export const NAMEFIRST_CODES = Object.keys(NAMEFIRST_SENTENCES);
Object.assign(BUILD, NAMEFIRST_SENTENCES);

// ---- worker introrules (2026-11-21): cold-open script checks (bti/script/cold_open.py, bti/script/validate.py).
export const INTRORULES_ISSUES = {
  cold_open_missing_name: (i) => {
    const a = i.args || {};
    const m = Array.isArray(a.missing) ? a.missing : [];
    const miss = m.map((k) => (k === 'title' ? 'tên bức tranh' : 'tên họa sĩ')).join(' và ') || 'tên tranh hoặc tên họa sĩ';
    return `Phần mở đầu (${a.chapter ?? i.chapter ?? 'c01'}) chưa đọc ${miss} trong lời dẫn bình thường (không tính trong ngoặc kép hay câu dịch chữ khắc).`;
  },
  cold_open_late_name: (i) => {
    const a = i.args || {};
    const late = Array.isArray(a.late) ? a.late.map((k) => (k === 'title' ? 'tên bức tranh' : 'tên họa sĩ')).join(' và ') : 'tên tranh và họa sĩ';
    return `Phần mở đầu đọc ${late} sau ${a.max_words ?? 72} từ đầu tiên. Hãy đưa cả hai vào khoảng 60 từ đầu.`;
  },
  cold_open_first_line_long: (i) => {
    const a = i.args || {};
    return `Câu mở đầu (${w(a.beat ?? i.beat)}) dài ${a.words ?? '?'} từ (nên tối đa ${a.max ?? 25} từ) và cần nêu tên tranh cùng họa sĩ.`;
  },
  cold_open_no_closing_question: (i) => {
    const a = i.args || {};
    return `Phần mở đầu chưa kết thúc bằng một câu hỏi mở (thiếu dấu ? ở ${w(a.beat ?? i.beat)}).`;
  },
  cold_open_roadmap: (i) => {
    const a = i.args || {};
    const found = Array.isArray(a.found) && a.found.length ? ` ("${a.found.join('", "')}")` : '';
    return `Dòng ${w(a.beat ?? i.beat)} có cụm từ sáo hoặc câu giới thiệu kế hoạch video${found}. Hãy đi thẳng vào bức tranh và câu hỏi mở.`;
  },
  cold_open_word_count: (i) => {
    const a = i.args || {};
    return a.min != null && a.max != null
      ? `Phần mở đầu dài ${a.words ?? '?'} từ (nên giữ trong khoảng ${a.min} đến ${a.max} từ).`
      : 'Độ dài phần mở đầu chưa phù hợp.';
  },
};
Object.assign(BUILD, INTRORULES_ISSUES);

// ---- worker idfix (2026-11-21): strip naming a non-cast thing on the main painting needs a light unless its region covers > 60% of the frame.
export const IDFIX_SENTENCES = {
  strip_without_light: (i) => {
    const a = i.args || {};
    const what = a.text ? ` “${a.text}”` : '';
    return `${fdShot(a)}: nhãn${what} gọi tên một vật (không phải nhân vật) trên tranh chính nhưng lúc nhãn hiện chưa có đèn rọi (HI-01/X-HI-01) hay vòng tròn (AN-01) cùng xuất hiện. Hãy thêm HI-01 vào vật đó (trừ khi vùng vật chiếm hơn 60% khung hình).`;
  },
};
export const IDFIX_CODES = Object.keys(IDFIX_SENTENCES);
Object.assign(BUILD, IDFIX_SENTENCES);

// worker introopen: first sentence identifies the painting and painter.
export const INTROOPEN_ISSUES = {
  cold_open_first_sentence_names: () => "Câu đầu cần nêu tên tranh và họa sĩ bằng lời dẫn, ngoài câu trích.",
};
Object.assign(BUILD, INTROOPEN_ISSUES);

// worker listmark
Object.assign(BUILD, { year_already_on_screen: (i) => `Năm ${i.args?.year ?? ""} đã hiện trong nhãn. Hãy bỏ năm lớn.` , strip_without_light: (i) => `${fdShot(i.args || {})}: Nhãn gọi tên vật chưa được rọi sáng. Hãy thêm đèn rọi hoặc vòng khoanh.` });

// ---- worker voiceplain (2026-11-22): attribution phrases in narration (bti/script/sourcenames.py, validate.py)
export const VOICEPLAIN_ISSUES = {
  attribution_phrase: (i) => `Dòng ${w(i.beat)} dùng cụm từ quy cho học giả hoặc cách đọc${Array.isArray(i.found) && i.found.length ? ' ("' + i.found.join('", "') + '")' : ''}. Hãy kể bằng giọng của kênh và nói rõ điều chưa chắc bằng từ giản dị.`,
};
Object.assign(BUILD, VOICEPLAIN_ISSUES);
// worker viewreview: remaining findings after the viewer review.
Object.assign(BUILD, {
  review_picture_mismatch: (i) => `${fdShot(i.args || {})}: Hình chưa cho thấy điều lời dẫn đang nói.`,
  review_context_missing: (i) => `${fdShot(i.args || {})}: Tên hoặc chi tiết chưa được giới thiệu rõ.`,
  review_picture_repeated: (i) => `${fdShot(i.args || {})}: Hình bị lặp ở những câu không liên quan.`,
  // camcalm
  review_camera_restless: (i) => `${fdShot(i.args || {})}: Máy quay chuyển động không hợp lý.`,
  review_mark_unneeded: (i) => `${fdShot(i.args || {})}: Vòng tròn, vùng làm tối hoặc nhãn chữ mà người xem không cần.`,
  // end camcalm

});
// worker introfix: redundant on-screen text is a viewer review finding.
Object.assign(BUILD, {
  review_text_wrong: (i) => `${fdShot(i.args || {})}: Chữ trên hình sai, lặp hoặc không bổ sung gì cho lời dẫn và hình ảnh.`,
});
Object.assign(STAGE_CODES.draft, {
  review_failed: 'Không xem lại được storyboard. Hãy thử lại sau khi kiểm tra cảnh và kết nối agent.',
});
// worker subjdraft: subject visibility, year_already_on_screen, and strip_without_light (no 60% size exemption).
export const SUBJDRAFT_SENTENCES = {
  subject_not_on_screen: (i) => {
    const a = i.args || {};
    const what = a.name ? ` “${a.name}”` : '';
    return `${fdShot(a)}: chưa thấy chủ thể${what} khi lời dẫn nhắc đến. Hãy chọn khung hình có chủ thể.`;
  },
  year_already_on_screen: (i) => {
    const a = i.args || {};
    const y = a.year ? ` ${a.year}` : '';
    return `${fdShot(a)}: năm${y} đã hiện trong nhãn đang mở. Hãy bỏ con số năm lớn.`;
  },
};
export const SUBJDRAFT_CODES = Object.keys(SUBJDRAFT_SENTENCES);
Object.assign(BUILD, SUBJDRAFT_SENTENCES, {
  strip_without_light: (i) => {
    const a = i.args || {};
    const what = a.text ? ` “${a.text}”` : '';
    return `${fdShot(a)}: nhãn${what} gọi tên một vật (không phải nhân vật) trên tranh chính nhưng lúc nhãn hiện chưa có đèn rọi (HI-01/X-HI-01) hay vòng tròn (AN-01) cùng xuất hiện. Hãy thêm HI-01 hoặc AN-01 vào vật đó.`;
  },
});

// ---- worker pictime (2026-11-26): borrowed pictures and maps must stay on screen at least 3.0 s.
export const PICTIME_SENTENCES = {
  outside_picture_brief: (i) => {
    const a = i.args || {};
    return `${fdShot(a)}: hình ngoài tranh chỉ hiện ${fdVn(a.got, 1)} giây, quá ngắn (cần ít nhất ${fdVn(a.min || 3, 1)} giây). Hãy cho cảnh bắt đầu từ đầu câu nhắc đến nó.`;
  },
  outside_picture_dropped: (i) => {
    const a = i.args || {};
    return `Dòng ${a.beat ?? '?'} có nhiều hình ngoài tranh nhưng không đủ chỗ cho mỗi hình ${fdVn(a.min || 3, 1)} giây nên phải bỏ bớt một hình.`;
  },
};
export const PICTIME_CODES = Object.keys(PICTIME_SENTENCES);
Object.assign(BUILD, PICTIME_SENTENCES);
// worker musicstep: errors from the optional music document and its job.
Object.assign(STAGE_CODES.export, {
  music_invalid: 'Nhạc không còn khớp video hoặc thư viện. Hãy chọn nhạc lại.',
  music_no_output: 'Chưa chọn được nhạc. Hãy thử lại.',
  agent_job_running: 'Agent đang làm việc khác trong dự án. Hãy chờ xong.',
});
// worker subjvis: a borrowed picture has no usable caption record.
export const SUBJVIS_SENTENCES = {
  borrowed_without_caption: (i) => `Hình mượn${i.args?.asset ? ` “${i.args.asset}”` : ''} chưa có thông tin phù hợp để ghi chú.`,
};
export const SUBJVIS_CODES = Object.keys(SUBJVIS_SENTENCES);
Object.assign(BUILD, SUBJVIS_SENTENCES);

// worker reviewfix: incomplete viewer review.
export const REVIEWFIX_SENTENCES = { review_incomplete: (i) => `Chưa xem được ${i.args?.count ?? "?"} cảnh.` };
export const REVIEWFIX_CODES = Object.keys(REVIEWFIX_SENTENCES);
Object.assign(BUILD, REVIEWFIX_SENTENCES);

// ---- worker scorecard: quality scorecard and contact sheets
STAGE_CODES.scorecard = {
  scorecard_not_ready: 'Cần có storyboard và tệp thời gian giọng đọc trước khi chấm điểm.',
  scorecard_failed: 'Chưa chấm điểm chất lượng được. Hãy kiểm tra storyboard và thử lại.',
  sheet_not_found: 'Không tìm thấy tờ ảnh này.',
};
for (const [k, v] of Object.entries(STAGE_CODES.scorecard)) BY_CODE_HTTP[k] = () => v;

// worker saytwice: repetition checks of outline and narration.
const SAYTWICE_SENTENCES = {
  fact_in_too_many_chapters: (i) => `Dữ kiện ${w(i.fact)} có trong các chương ${(i.chapters || []).join(', ')}. Chỉ giữ một chỗ chính và tối đa một lần nhắc lại.`,
  fact_said_too_often: (i) => `Dữ kiện ${w(i.fact)} được nhắc quá hai lần: ${(i.places || []).join('; ')}. Hãy cắt hoặc gộp để còn tối đa hai lần.`,
  return_same_words: (i) => `Các dòng ${(i.beats || []).join(', ')} lặp cụm “${i.words || ''}” khi nói cùng dữ kiện. Hãy viết lần sau bằng lời mới và cho một lý do mới.`,
  sentence_repeated: (i) => `Các dòng ${(i.beats || []).join(', ')} lặp cụm “${i.words || ''}”. Hãy viết lại câu sau.`,
};
export const SAYTWICE_CODES = Object.keys(SAYTWICE_SENTENCES);
Object.assign(BUILD, SAYTWICE_SENTENCES);
// worker apikey
export const APIKEY_CODES = ['claude_api_key_missing'];
const APIKEY_SENTENCE = 'Chưa có khóa Anthropic API. Hãy đặt ANTHROPIC_API_KEY vào tệp .env trên máy chủ rồi thử lại.';
for (const stage of ['draft', 'picks', 'title', 'script', 'settings']) {
  if (STAGE_CODES[stage]) STAGE_CODES[stage].claude_api_key_missing = APIKEY_SENTENCE;
}
BY_CODE_HTTP.claude_api_key_missing = () => APIKEY_SENTENCE;

// worker stalechap: chapter in narration that is not in the approved outline.
export const STALECHAP_SENTENCES = {
  chapter_not_in_outline: (i) => `Chương ${w(i.chapter)} có trong lời dẫn nhưng không có trong dàn ý. Hãy xóa chương này hoặc viết lại lời dẫn theo dàn ý đã duyệt.`,
};
export const STALECHAP_CODES = Object.keys(STALECHAP_SENTENCES);
Object.assign(BUILD, STALECHAP_SENTENCES);

// mapnames: scorecard gate.
export const MAPNAMES_CODES = ['vietnamese_on_screen'];
BY_CODE_HTTP.vietnamese_on_screen = () => 'Có chữ tiếng Việt trên màn hình hoặc chưa kiểm tra.';
BUILD.vietnamese_on_screen = () => 'Có chữ tiếng Việt trên màn hình hoặc chưa kiểm tra.';
// worker ground: outline structure and narration returns.
export const GROUND_SENTENCES = {
  ground_missing: () => 'Chương thứ hai cần là phần Nền. Hãy thêm hoặc đổi vai trò của chương.',
  ground_budget: (i) => `Độ dài phần Nền ${w(i.chapter)} ngoài khoảng 8–18% mục tiêu. Hãy điều chỉnh số từ.`,
  ground_fact_late: (i) => `Dữ kiện ${w(i.fact)} xuất hiện ở mở đầu rồi mãi đến ${w(i.chapter)} mới trở lại. Hãy kể trong phần Nền.`,
  ground_told_again: (i) => `Dòng ${w(i.beat)} kể lại dữ kiện của phần Nền. Hãy chỉ nhắc ngắn để phục vụ ý mới.`,
};
export const GROUND_CODES = Object.keys(GROUND_SENTENCES);
Object.assign(BUILD, GROUND_SENTENCES);

// worker pointseq: pointer word check and viewer-review named_not_seen finding.
export const POINTSEQ_SENTENCES = {
  point_word_not_name: (i) => {
    const a = i.args || {};
    const mom = a.moment ?? i.moment ?? '?';
    const word = a.word ?? '?';
    const reg = a.region ?? i.region ?? '?';
    return `Đoạn ${mom}: từ “${word}” không gọi tên vùng “${reg}” (hoặc đoạn đang nói về ý niệm). Hãy chuyển dấu chỉ sang đúng từ gọi tên vùng hoặc bỏ dấu chỉ.`;
  },
  review_named_not_seen: (i) => `${fdShot(i.args || {})}: Vật được gọi tên trong lời dẫn không dễ thấy trên khung hình (bị cắt, quá nhỏ, bị làm tối hoặc chỉ nhầm vật khác).`,
};
export const POINTSEQ_CODES = Object.keys(POINTSEQ_SENTENCES);
Object.assign(BUILD, POINTSEQ_SENTENCES);
// worker endturn: ending limits and the planned return to earlier facts.
const ENDTURN_SENTENCES = {
  closing_too_long: (i) => `Đoạn kết ${w(i.chapter)} tối đa 80 từ và câu cuối tối đa 25 từ. Bỏ phần kể lại và lịch sử mới.`,
  ending_too_long: (i) => `Phần trả lời và đoạn kết ${w(i.chapter)} dài hơn 140 từ. Hãy giữ cả hai trong khoảng 90–140 từ.`,
  closing_extra_facts: (i) => i.facts?.length
    ? `Hãy kể dữ kiện ${i.facts.join(', ')} ở chương trước khi nhắc lại trong đoạn kết.`
    : 'Đoạn kết ghi tối đa một nhận định và ba dữ kiện đã kể ở các chương trước.',
  closing_budget_high: () => 'Giữ ngân sách đoạn kết tối đa 80 từ.',
  ending_length: () => 'Phần trả lời và đoạn kết dài trong khoảng 90–140 từ.',
};

// worker narrcheck: observational narration measures.
export const NARRCHECK_SENTENCES = {
  softener_density: (i) => `Dòng ${w(i.beat)} có nhiều từ rào đón: “${i.sentence || ''}”. Hãy bỏ từ không cần thiết.`,
  softener_stack: (i) => `Dòng ${w(i.beat)} dùng nhiều từ rào đón trong một câu: “${i.sentence || ''}”. Hãy giữ tối đa một từ cần thiết.`,
  ledger_words: (i) => `Dòng ${w(i.beat)} dùng từ cân đo: “${i.sentence || ''}”. Hãy nói bằng hình ảnh cụ thể.`,
  instruction_echo: (i) => `Dòng ${w(i.beat)} lặp lời hướng dẫn “${i.found || ''}”. Hãy viết lại bằng lời mới.`,
  too_many_things: (i) => `Dòng ${w(i.beat)} có thể nhắc quá nhiều thứ quá nhanh: “${i.sentence || ''}”. Hãy tách câu hoặc giảm số hình.`,
  opener_repeated: (i) => `Dòng ${w(i.beat)} có câu mở bằng Or hoặc là câu thứ ba liên tiếp trong chương mở bằng cùng một từ (And, But, So hoặc Now): “${i.sentence || ''}”. Hãy đổi cách mở câu.`,
  look_invites: (i) => `Dòng ${w(i.beat)} có lời mời nhìn vượt giới hạn: “${i.sentence || ''}”. Hãy dẫn vào chi tiết bằng vị trí của nó, và chỉ mời người xem nhìn khi cần chuyển mắt sang một chỗ xa.`,
};
// worker ivoice: narration voice and closing measures.
Object.assign(NARRCHECK_SENTENCES, {
  i_too_few: (i) => `Chỉ có ${i.count ?? 0} câu dùng ngôi tôi. Hãy dùng ngôi tôi sáu đến mười lần trong toàn bài.`,
  closing_too_long: ENDTURN_SENTENCES.closing_too_long,
});

// ---- worker nochop: narration pace warnings.
Object.assign(NARRCHECK_SENTENCES, {
  too_many_things: (i) => `Dòng ${w(i.beat)} nhắc nhiều hình quá nhanh: “${i.sentence || ''}”. Hãy giảm số hình hoặc nói thêm về từng hình.`,
  beats_too_thin: (i) => `Chương ${w(i.chapter)} có ${i.count} trên ${i.total} dòng chỉ gồm một câu dưới 14 từ. Hãy nối hoặc phát triển thêm các dòng ngắn.`,
});

// worker echofix: narrator I measures.
Object.assign(NARRCHECK_SENTENCES, {
  i_in_ground: (i) => `Dòng ${w(i.beat)} dùng ngôi tôi trong phần bối cảnh: “${i.sentence || ''}”. Hãy kể sự việc rõ ràng, không dùng ngôi tôi.`,
  i_concludes_nothing: (i) => `Dòng ${w(i.beat)} dùng ngôi tôi mà không đưa ra kết luận: “${i.sentence || ''}”. Hãy nêu một nhận định rõ ràng.`,
});

// worker cardhold: conversational opinion warnings.
Object.assign(NARRCHECK_SENTENCES, {
  i_bookish: (i) => `Dòng ${w(i.beat)} dùng cách nói quá sách vở. Hãy viết lại dòng này như lời nói tự nhiên.`,
  view_form_repeated: (i) => `Dòng ${w(i.beat)} mở bằng “${i.form || ''}” lần thứ ${i.count ?? 0}. Hãy đổi cách nói ở dòng này.`,
});

// worker endcheck: short ending checks.
Object.assign(NARRCHECK_SENTENCES, {
  answer_too_long: (i) => `Phần trả lời ${w(i.chapter)} quá 60 từ. Đi thẳng vào chi tiết đã dành cho câu trả lời rồi trả lời; đừng kể lại hai khả năng.`,
  ending_too_long: ENDTURN_SENTENCES.ending_too_long,
});
export const NARRCHECK_CODES = Object.keys(NARRCHECK_SENTENCES);
Object.assign(BUILD, NARRCHECK_SENTENCES);

// worker formrules: label word limit check.
export const FORMRULES_SENTENCES = {
  label_too_long: (i) => {
    const a = i.args || {};
    const mom = a.moment ?? i.moment ?? '?';
    const reg = a.region ?? i.region ?? '?';
    const text = a.text ?? i.text ?? '';
    const maxW = a.max_words ?? 3;
    return `Đoạn ${mom}: nhãn “${text}” cho vùng “${reg}” quá dài (tối đa ${maxW} từ). Hãy rút gọn thành tên riêng ngắn gọn của chi tiết.`;
  },
};
export const FORMRULES_CODES = Object.keys(FORMRULES_SENTENCES);
Object.assign(BUILD, FORMRULES_SENTENCES);
Object.assign(BUILD, {
  region_small_in_frame: (i) => {
    const a = i.args || {};
    const where = i.moment ?? a.moment ?? '?';
    const region = a.region ? `vùng “${a.region}”` : 'chi tiết';
    const size = a.pct != null && a.w != null && a.h != null
      ? `${a.pct}% khung hình (${a.w} x ${a.h} px, quá cao hoặc quá hẹp)` : 'một phần quá nhỏ của khung hình';
    return `Đoạn ${where}: ${region} chỉ chiếm ${size}. Hãy tạo vùng mới cho một phần vừa khung hình, hoặc chọn góc nhìn cho thấy chi tiết cùng với điều lời dẫn gọi tên.`;
  },
  view_out_and_back: (i) => {
    const a = i.args || {};
    const where = i.moment ?? a.moment ?? '?';
    const region = a.region ? `vùng “${a.region}”` : 'vùng này';
    return `Đoạn ${where}: máy quay kéo ra khỏi ${region} rồi lại đẩy trở vào. Hãy giữ góc nhìn rộng hơn cho câu này, hoặc giữ ${region} xuyên suốt cả ba đoạn.`;
  },
});
// worker leftovers: the export waits for the owner's decision.
export const LEFTOVERS_SENTENCES = {
  automatic_export_blocked: () => 'Hãy sửa các lỗi được liệt kê hoặc tự xem lại và xuất video.',
  review_leftovers_need_owner: () => 'Hãy xem các điểm còn lại ở bước Xuất video và tự cho phép xuất.',
};
export const LEFTOVERS_CODES = Object.keys(LEFTOVERS_SENTENCES);
Object.assign(BUILD, LEFTOVERS_SENTENCES);
Object.assign(STAGE_CODES.export, { review_leftovers_need_owner: LEFTOVERS_SENTENCES.review_leftovers_need_owner() });
Object.assign(BY_CODE_HTTP, LEFTOVERS_SENTENCES);

// worker unifycode: old and current review spellings describe the same family.
const unifycodeReviewSentence = (i) => `${fdShot(i.args || {})}: Hình chưa cho thấy rõ điều lời dẫn đang nói.`;
Object.assign(BUILD, {
  review_picture_mismatch: unifycodeReviewSentence,
  review_named_not_seen: unifycodeReviewSentence,
  review_main_painting_partial: () => 'Ảnh tranh chính chỉ chụp một phần tác phẩm.',
});

// worker markmiss: missing viewer marks.
Object.assign(BUILD, { review_mark_missing: (i) => `${fdShot(i.args || {})}: Thiếu dấu chỉ hoặc chữ đọc.` });

// worker holdfix: opening painting validation.
Object.assign(BUILD, { first_moment_not_whole: () => 'Đoạn đầu cần hiện cả bức tranh. Hãy đổi hình của đoạn đầu thành cả bức tranh.' });
// worker closeview: closing view validation.
Object.assign(BUILD, {
  closing_view_changes: () => 'Giữ một góc nhìn bao quát chủ thể của video suốt đoạn kết. Đánh dấu những gì lời dẫn gọi tên ngay trên góc nhìn đó.',
  closing_view_detail: () => 'Chọn vùng đủ rộng trong tranh để thấy chủ thể của video. Dùng toàn tranh nếu vùng hẹp hơn không bao quát được chủ thể.',
});

// worker viewfact: source authors' views.
const VIEWFACT_SENTENCES = {
  views_none: () => 'Bảng dữ kiện không có nhận định của tác giả; lời dẫn sẽ không dùng ngôi tôi.',
  view_in_ground: (i) => `Nhận định ${w(i.fact)} nằm trong phần mở đầu hoặc bối cảnh ${w(i.chapter)}. Hãy chuyển sang chương khác.`,
  closing_no_view: () => 'Đoạn kết chưa có nhận định trong danh sách dữ kiện. Hãy dành một nhận định cho đoạn kết.',
  i_without_view: (i) => `Dòng ${w(i.beat)} dùng ngôi tôi cho một ý không có nhận định tương ứng trong bảng dữ kiện. Hãy kể một nhận định trong bảng hoặc kể rõ sự việc mà không dùng ngôi tôi.`,
  view_unused: (i) => `Nhận định ${w(i.fact)} đã được đưa vào dàn ý nhưng chưa có dòng nào dẫn đến.`,
  fact_untold: (i) => `Dữ kiện ${w(i.fact)} được ghi cho chương ${w(i.chapter)} nhưng chưa có dòng nào của chương đó kể.`,
  closing_extra_facts: ENDTURN_SENTENCES.closing_extra_facts,
  closing_last_not_view: (i) => `Video chưa kết bằng nhận định dành cho đoạn kết (${w(i.fact)}). Hãy để nhận định ấy là câu cuối, không thêm gì sau nó.`,
  i_too_few: (i) => `Chỉ có ${i.count ?? 0} câu dùng ngôi tôi. Hãy dùng ngôi tôi cho ${i.minimum ?? 0} nhận định có trong dàn ý.`,
};
export const VIEWFACT_CODES = Object.keys(VIEWFACT_SENTENCES);
Object.assign(BUILD, VIEWFACT_SENTENCES);

// worker reviewmodel
const REVIEWMODEL_CODES = {
  agy_credit: 'Tài khoản Antigravity đã hết hạn mức hoặc số dư. Hãy nạp thêm hoặc chọn mô hình khác.',
  claude_credit: 'Tài khoản Claude Code đã hết số dư (credit). Hãy nạp thêm tiền hoặc chọn agent khác.',
};
for (const stage of ['draft', 'picks', 'title', 'script', 'settings', 'export']) {
  if (STAGE_CODES[stage]) Object.assign(STAGE_CODES[stage], REVIEWMODEL_CODES);
}
for (const [k, v] of Object.entries(REVIEWMODEL_CODES)) BY_CODE_HTTP[k] = () => v;

// worker capall: visual plan picture captions.
Object.assign(BUILD, { picture_no_caption: () => 'Hình mượn chưa có chú thích. Hãy viết chú thích từ thông tin của hình.', picture_unnameable: () => 'Hình mượn thiếu thông tin để đặt tên. Hãy chọn hoặc tìm hình khác.' });

// worker endcheck: outline budget and ending information.
Object.assign(BUILD, {
  answer_budget_high: () => 'Giữ ngân sách phần trả lời tối đa 60 từ.',
  closing_budget_high: ENDTURN_SENTENCES.closing_budget_high,
  ending_length: ENDTURN_SENTENCES.ending_length,
});

// worker calmopen: calm opening plan checks.
Object.assign(BUILD, {
  opening_cut_in_sentence: () => 'Giữ một cảnh cho cả câu, hiện hai người cùng nhau và dùng dấu chỉ cho các vật được nhắc đến.',
  opening_view_short: () => 'Giữ cảnh mở đầu ít nhất 5 giây. Ghép câu ngắn với câu bên cạnh, hiện hai người cùng nhau và dùng dấu chỉ cho các vật được nhắc đến.',
});

// worker namecards: name-card placement checks.
Object.assign(BUILD, {
  intro_thing_not_needed: () => 'Bỏ nhãn tên vật vì lời kể đã giải thích từ này, rồi tắt nhãn.',
  intro_thing_not_shown: () => 'Hiện trọn vật hoặc bỏ nhãn tên.',
  intro_place_on_painting: () => 'Chuyển nhãn sang hình mượn của địa điểm hoặc tác phẩm, hoặc bỏ nhãn và tắt nhãn.',
});

// worker endcard: the ending card (bti/script/endcard.py): its refusal and its two checks of the close
BY_CODE_HTTP.ending_card_no_painting = () => 'Dự án này không làm từ một bức tranh trong thư viện nên không có thẻ kết. Lập dàn ý không cần thẻ kết.';
Object.assign(BUILD, {
  closing_on_do_not_use: (i) => `Đoạn kết ${i.chapter || ''} dùng dữ kiện ${i.fact || ''} dựa vào đoạn sách ${(i.paragraphs || []).join(', ')}, mà thẻ kết nói phần kết không được dựa vào. Hãy cho đoạn kết một nhận định hoặc một chi tiết nhìn thấy được của chủ thể câu hỏi, dựa vào đoạn sách khác.`,
  close_on_do_not_use: (i) => `Đoạn kết (${i.beat || i.chapter || ''}) dựa vào dữ kiện ${i.fact || ''}, mà mọi nguồn của nó (${(i.paragraphs || []).join(', ')}) đều là đoạn sách thẻ kết loại ra. Hãy viết lại đoạn kết thành một cái nhìn cuối về chủ thể của câu hỏi.`,
});

/** worker endcard: the sentence of a failed ending-card job (a script job: `error_kind`); the card's own refusal has its own words, the rest are those of any model job. */
export function cardJobErrorText(job) {
  if (job?.error_kind === 'validation') return { text: 'Mô hình trả thẻ kết hai lần mà vẫn bị từ chối (mã đoạn sách không có trong nguồn, số câu hỏi hoặc độ dài đoạn kết mẫu không đúng). Dàn ý sẽ được lập không có thẻ kết.', detail: String(job?.error || '') };
  if (job?.error_kind === 'config' && !isVietnamese(String(job?.error || ''))) return { text: 'Dự án này không làm từ một bức tranh trong thư viện nên không có thẻ kết.', detail: String(job?.error || '') };
  return jobErrorText(job);
}

// worker srcrefresh: "Cập nhật nguồn sách" (sources.refresh, bti/library/refresh.py)
Object.assign(BY_CODE_HTTP, {
  sources_job_running: () => 'Dự án đang có một việc chạy. Chờ việc đó xong (hoặc dừng nó) rồi cập nhật nguồn sách.',
  sources_no_library: () => 'Dự án này không làm từ một bức tranh trong thư viện nên không lấy lại được nguồn sách.',
  sources_work_missing: () => 'Một nguồn sách của dự án không còn trong thư viện. Dựng lại thư viện hoặc tạo dự án mới từ bức tranh.',
});

// worker fixes5
Object.assign(BUILD, {
  outline_short: (i) => `Dàn ý có ${i.words} từ, dưới mức thường dùng khoảng 900 từ.`,
  fact_on_do_not_use_all: (i) => `Chương ${i.chapter} dùng dữ kiện ${i.fact} chỉ dựa vào đoạn sách bị loại khỏi cả video (${(i.paragraphs || []).join(', ')}).`,
  words_under: (_, raw) => {
    const match = /Only (\d+) words, under 70% of (?:the target|the outline’s) (\d+)/i.exec(raw);
    return match ? `Lời dẫn có ${match[1]} từ, dưới 70% số từ của dàn ý (${match[2]} từ).` : 'Lời dẫn ngắn hơn 70% số từ của dàn ý.';
  },
  words_off_target: (_, raw) => {
    const match = /(\d+) words; (?:the target is|the outline budgets) (\d+)/i.exec(raw);
    return match ? `Lời dẫn có ${match[1]} từ, lệch hơn 20% so với dàn ý (${match[2]} từ).` : 'Số từ lời dẫn lệch dàn ý hơn 20%.';
  },
  ground_budget: (i) => `Độ dài phần Nền ${w(i.chapter)} ngoài khoảng 8–18% tổng số từ của dàn ý.`,
});

// worker coldopen
Object.assign(BUILD, {
  cold_open_too_many_facts: (i) => `Phần mở đầu (${w(i.chapter ?? i.args?.chapter)}) có quá nhiều dữ kiện. Chỉ giữ tối đa ${i.args?.max ?? 3} dữ kiện.`,
  cold_open_side_fact: (i) => `Dữ kiện ${w(i.fact ?? i.args?.fact)} thuộc phần bên lề hoặc bối cảnh. Hãy bỏ khỏi phần mở đầu.`,
  cold_open_budget: (i) => `Phần mở đầu dự kiến ${i.args?.words ?? '?'} từ. Hãy giảm xuống tối đa ${i.args?.max ?? 90} từ.`,
  opening_close_view: () => 'Phần mở đầu chỉ dùng toàn tranh, cả nhóm người, trọn một nhân vật hoặc trọn một phần của tác phẩm (một tấm của bộ tranh, chạy gần hết chiều cao hoặc chiều ngang); chỉ vật nhỏ bằng dấu chỉ trong khung rộng. Riêng câu kể điểm ngoặt được tiến gần đến vật nhỏ.',
  explainer_marks: (i) => `Cảnh ${w(i.args?.moment ?? i.moment)} vừa hiện trục thời gian hoặc sơ đồ quan hệ vừa đánh dấu chi tiết trên tranh, nhưng lúc đó tranh không có trên màn hình. Hãy bỏ các dấu, hoặc cho hiện bức tranh ở cảnh này.`,
  explainer_misplaced: (i) => `Cảnh ${w(i.args?.moment ?? i.moment)} đặt ${i.args?.kind === 'time axis' ? 'trục thời gian' : i.args?.kind === 'family tree' ? 'cây quan hệ' : 'bảng so sánh số'} ở chỗ không được phép (30 giây đầu, chương kết hoặc phần cuối). Hãy chuyển sang một chương giữa.`,
  card_first_sight_missing: (i) => `Câu hỏi ${i.question} chưa nói người xem thấy gì đầu tiên.`,
  card_opening_kind_unknown: (i) => `Câu hỏi ${i.question} có loại dữ kiện mở đầu không rõ.`,
  card_opening_none_has_fact: (i) => `Câu hỏi ${i.question} chọn “không có” nhưng vẫn ghi dữ kiện mở đầu.`,
  card_opening_missing_evidence: (i) => `Câu hỏi ${i.question} thiếu dữ kiện mở đầu hoặc đoạn sách làm nguồn.`,
  card_opening_unknown_paragraph: (i) => `Dữ kiện mở đầu của câu hỏi ${i.question} dẫn đoạn sách ngoài nguồn: ${(i.paragraphs || []).join(', ')}.`,
  card_opening_is_answer: (i) => `Dữ kiện mở đầu của câu hỏi ${i.question} tiết lộ điều dành cho phần trả lời.`,
});

// worker linescript
Object.assign(BUILD, {
  fact_no_mark: (i) => `Dữ kiện ${i.fact} chưa có vai trò. Hãy thêm một dấu vào phần thứ hai của dòng dữ kiện.`,
  chapter_no_step: (i) => `Chương ${i.chapter} chưa dùng dữ kiện đánh dấu “bước” hoặc “phía kia”. Hãy chuyển phần bên lề và bối cảnh vào chương có bước phù hợp, hoặc bỏ đi.`,
  off_line_share: (i) => `Dàn ý dự kiến dành khoảng ${i.args?.pct}% số từ cho phần bên lề và bối cảnh, vượt mức ${i.args?.limit}%. Phần lớn nằm ở ${(i.chapters || []).join(', ')}.`,
  ground_mark_elsewhere: (i) => `Dữ kiện ${i.fact} đánh dấu “nền” nhưng vắng ở cả phần mở đầu và phần Nền.`,
  line_share: (i) => Object.entries(i.args?.shares || {}).map(([mark, pct]) => `${FACT_MARK[mark]} ${pct}%`).join(', '),
  off_line_over: (i) => `Lời dẫn dành khoảng ${i.args?.pct}% số từ cho phần bên lề và bối cảnh. Mức của dàn ý là ${i.args?.limit}%.`,
  reader_chapter_adds_nothing: (i) => `Người xem lần đầu thấy chương ${i.chapter} chưa cho họ biết điều gì cần để trả lời câu hỏi.`,
  reader_lost: (i) => `Người xem lần đầu chưa hiểu vì sao họ được nghe đoạn ${i.args?.paragraph} (${i.beat}).`,
  reader_answer_unprepared: (i) => i.args?.missing ? `Để hiểu câu trả lời, người xem lần đầu cần biết thêm “${i.args.missing}”.` : 'Người xem lần đầu chưa thấy câu trả lời bắt nguồn từ những gì họ đã nghe.',
  reader_unexplained: (i) => 'Người xem lần đầu muốn biết thêm về ' + (i.args?.unexplained || []).join(', ') + '.',
  reader_question: (i) => `Người xem lần đầu hiểu câu hỏi là “${i.args?.question || 'chưa rõ'}” và câu trả lời là “${i.args?.answer || 'chưa rõ'}”.`,
  reader_skipped: () => 'Chưa có nhận xét của người xem lần đầu.',
});

// worker bridge
Object.assign(BUILD, {
  cold_open_no_closing_question: () => 'Kết thúc phần mở đầu bằng câu hỏi cốt lõi, rồi đến một lời mời cuối ngắn.',
  cold_open_bridge_missing: () => 'Thêm một lời mời cuối ngắn ngay sau câu hỏi mở đầu.',
  cold_open_bridge_length: () => 'Giữ lời mời cuối trong 3–14 từ.',
  bridge_generic: () => 'Gọi tên một chi tiết của tác phẩm trong câu dẫn.',
  bridge_repeats: (i) => `Viết lời mời cuối bằng lời mới. Câu này trùng nguyên văn với video ${w(i.previous)}.`,
  bridge_view_changes: () => 'Giữ góc nhìn của câu hỏi đến hết câu dẫn. Bỏ dấu chỉ và chữ mới.',
  outro_missing: () => 'Thêm một lời mời sau đoạn kết.',
  outro_order: () => 'Đặt đúng một đoạn kết, rồi đến đúng một lời mời cuối.',
  outro_role: () => 'Giữ vai trò lời mời cuối như trong dàn ý.',
  outro_card: () => 'Tắt thẻ chương cho lời mời cuối.',
  outro_facts: () => 'Bỏ mọi dữ kiện khỏi lời mời cuối.',
  outro_budget: () => 'Đặt ngân sách lời mời cuối là 12–28 từ.',
  outro_beats: () => 'Viết lời mời cuối trong một đoạn.',
  outro_word_count: () => 'Giữ lời mời cuối trong 12–28 từ.',
  outro_sentences: () => 'Viết lời mời cuối bằng một hoặc hai câu.',
  outro_two_asks: () => 'Chỉ mời người xem bình luận hoặc đăng ký kênh.',
  outro_banned: () => 'Thay câu sáo trong lời mời cuối bằng lời của video này.',
  outro_tells_fact: () => 'Bỏ con số và dữ kiện khỏi lời mời cuối.',
  outro_repeats: (i) => `Viết lời mời cuối bằng lời mới. Đoạn này trùng cách nói trong video ${w(i.previous)}.`,
  closing_view_outro_marks: () => 'Giữ nguyên góc nhìn của đoạn kết. Bỏ dấu chỉ và chữ mới trong lời mời cuối.',
  closing_last_not_view: (i) => `Đặt nhận định ${w(i.fact)} ở câu cuối của đoạn kết, trong một đoạn có dẫn nhận định đó.`,
  hard_words: (i) => `Thay “${w(i.word)}” bằng một từ tiếng Anh thông dụng hơn.`,
});

// worker plain
Object.assign(BUILD, {
  facts_overlap: (i) => `Hai dữ kiện ${w(i.facts?.[0])} và ${w(i.facts?.[1])} cùng nói “${w(i.words)}”.`,
  fact_left_out_for_viewer: (i) => `Chương ${w(i.chapter)} lược dữ kiện ${w(i.fact)} sau lượt đọc thử.`,
  hard_words: (i) => `Người xem lần đầu chưa hiểu “${w(i.word)}”.`,
});
Object.assign(STAGE_CODES.export, {
  ident_repeats: 'Nhạc nhận diện đã dùng gần đây. Hãy chọn bản thu khác.',
  main_repeats: 'Nhạc nền chính đã dùng gần đây. Hãy chọn bản thu khác.',
  recording_over_half: 'Một bản thu chiếm quá nửa video. Hãy rút ngắn hoặc đổi bớt nhạc.',
});

// brief 7: two narrations per run (bti/script/versions.py): the three warnings a two-version job can leave on the narration
Object.assign(BUILD, {
  judge_failed: () => 'Đã viết hai bản lời dẫn. Bước chấm chọn không cho kết quả. Bản còn lại vẫn được lưu bên cạnh.',
  second_version_failed: () => 'Bản lời dẫn thứ hai không viết được, nên bản thứ nhất được giữ và không có bước chấm chọn.',
  second_writer_unavailable: () => 'Agent riêng cho bản thứ hai chưa dùng được. Agent chính đảm nhận bản thứ hai.',
  judge_pick_not_stored: () => 'Bản thứ hai được chọn, nhưng lời dẫn đã được sửa hoặc duyệt trong lúc đó, nên bản của bạn được giữ. Bản được chọn vẫn được lưu bên cạnh.',
});
