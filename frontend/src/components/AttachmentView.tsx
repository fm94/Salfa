/* Inline attachment rendering: user images / file chips and generated screenshots in chat. */

import { Download, FileText, ImageOff } from 'lucide-react';
import type { Attachment } from '../lib/types';
import { downloadAttachment, formatBytes, openAttachment, useAttachmentUrl } from '../lib/attachments';
import { cls } from '../lib/format';

export function AttachmentImage({
  attachment, className, testId = 'attachment-image', alt,
}: {
  attachment: Attachment;
  className?: string;
  testId?: string;
  alt?: string;
}) {
  const { url, error } = useAttachmentUrl(attachment.id);
  if (error) {
    return (
      <span className={cls('att-image att-image--err', className)} data-testid={`${testId}-error`} title={`Could not load ${attachment.name}`}>
        <ImageOff size={16} />
      </span>
    );
  }
  if (!url) {
    return <span className={cls('att-image att-image--loading', className)} data-testid={`${testId}-loading`} aria-label={`Loading ${attachment.name}`} />;
  }
  return (
    <button
      type="button"
      className={cls('att-image-btn', className)}
      title={`${attachment.name} — ${formatBytes(attachment.size)} (click to open)`}
      onClick={() => { void openAttachment(attachment); }}
      data-testid={testId}
      data-attachment-id={attachment.id}
    >
      <img src={url} alt={alt || attachment.name} loading="lazy" />
    </button>
  );
}

export function UserAttachments({ attachments }: { attachments: Attachment[] }) {
  if (!attachments.length) return null;
  const images = attachments.filter((a) => a.kind === 'image');
  const files = attachments.filter((a) => a.kind !== 'image');
  return (
    <div className="msg__attachments" data-testid="msg-attachments">
      {images.length > 0 && (
        <div className="msg__att-images" data-testid="msg-attachment-images">
          {images.map((a) => (
            <AttachmentImage key={a.id} attachment={a} testId="msg-attachment-image" className="msg__att-image" />
          ))}
        </div>
      )}
      {files.length > 0 && (
        <div className="msg__att-files">
          {files.map((a) => (
            <button
              key={a.id}
              type="button"
              className="att-file"
              title={`Download ${a.name}`}
              onClick={() => { void downloadAttachment(a).catch(() => undefined); }}
              data-testid="msg-attachment-file"
              data-attachment-id={a.id}
            >
              <FileText size={13} />
              <span className="att-file__name truncate">{a.name}</span>
              <span className="att-file__size">{formatBytes(a.size)}</span>
              <Download size={12} className="att-file__dl" />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function GeneratedImages({ images, testId = 'generated-image' }: { images: Attachment[]; testId?: string }) {
  if (!images.length) return null;
  return (
    <div className="msg__images" data-testid="msg-images">
      {images.map((a) => (
        <AttachmentImage key={a.id} attachment={a} testId={testId} className="msg__generated" />
      ))}
    </div>
  );
}
