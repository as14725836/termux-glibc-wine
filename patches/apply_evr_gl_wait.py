#!/usr/bin/env python3
"""Port DWProton 7f6cee7b and b9564dd0 to Wine source trees."""
import sys
from pathlib import Path

HELPERS = r"""/* Preroll may deliver samples before the presentation clock starts. */
static void video_renderer_begin_streaming(struct video_renderer *renderer)
{
    HRESULT hr;

    if (renderer->flags & EVR_STREAMING)
        return;

    renderer->flags |= EVR_STREAMING;
    IMFTransform_ProcessMessage(renderer->mixer, MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0);
    if (FAILED(hr = IMFVideoPresenter_ProcessMessage(renderer->presenter, MFVP_MESSAGE_BEGINSTREAMING, 0)))
    {
        WARN("Failed to start presenter, hr %#lx.\n", hr);
        renderer->flags &= ~EVR_STREAMING;
        IMFTransform_ProcessMessage(renderer->mixer, MFT_MESSAGE_NOTIFY_END_STREAMING, 0);
    }
}

static void video_renderer_end_streaming(struct video_renderer *renderer)
{
    if (!(renderer->flags & EVR_STREAMING))
        return;

    renderer->flags &= ~EVR_STREAMING;
    IMFTransform_ProcessMessage(renderer->mixer, MFT_MESSAGE_NOTIFY_END_STREAMING, 0);
    IMFVideoPresenter_ProcessMessage(renderer->presenter, MFVP_MESSAGE_ENDSTREAMING, 0);
}"""

OLD_WAIT = r"""        /* Timeouts near 0xffffffffffffffff may immediately return GL_TIMEOUT_EXPIRED,
         * possibly because macOS internally adds some slop to the timer. To avoid this,
         * we use a large number that isn't near the point of overflow (macOS 10.12.5).
         */
        GLenum gl_ret = GL_EXTCALL(glClientWaitSync(fence->object.sync,
                GL_SYNC_FLUSH_COMMANDS_BIT, ~(GLuint64)0 >> 1));
        checkGLcall("glClientWaitSync");"""

NEW_WAIT = r"""        unsigned int attempts = 0;
        GLenum gl_ret;

        /* Avoid overflow when drivers convert a relative timeout to an absolute
         * deadline. Bound retries in case the GPU stops making progress. */
        do
        {
            gl_ret = GL_EXTCALL(glClientWaitSync(fence->object.sync, GL_SYNC_FLUSH_COMMANDS_BIT, 1000000000));
            checkGLcall("glClientWaitSync");
        } while (gl_ret == GL_TIMEOUT_EXPIRED && ++attempts < 5);"""


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f'Expected one occurrence of {old[:70]!r}')
    return text.replace(old, new)


def evr(text):
    if 'EVR_STREAMING' in text:
        if (HELPERS not in text or text.count('video_renderer_begin_streaming(renderer);') != 2
                or text.count('video_renderer_end_streaming(renderer);') != 3):
            raise ValueError('Incomplete EVR streaming changes')
        return text
    if 'video_renderer_preroll_NotifyPreroll(' not in text:
        return text
    flag = '    EVR_PRESENTER_INITED_SERVICES = 0x8,\n};'
    text = once(text, flag, flag[:-2] + '    EVR_STREAMING = 0x10,\n};')
    shutdown = '        renderer->flags |= EVR_SHUT_DOWN;'
    text = once(text, shutdown, shutdown + '\n        video_renderer_end_streaming(renderer);')
    start = text.index('video_renderer_preroll_NotifyPreroll(')
    end = text.index('\n}', start)
    body = text[start:end]
    if 'size_t stream_count;' in text:
        body = body.replace('NotifyPreroll: start_time %s, stream_count %u.',
                            'NotifyPreroll: start_time %s, stream_count %Iu.')
    loop = '        for (i = 0; i < renderer->stream_count; ++i)'
    body = once(body, loop, '        if (renderer->state == EVR_STATE_STOPPED && renderer->stream_count)\n'
                            '            video_renderer_begin_streaming(renderer);\n\n' + loop)
    text = text[:start] + body + text[end:]
    uninit = 'video_renderer_uninitialize(struct video_renderer *renderer)\n{\n'
    text = once(text, uninit, uninit + '    video_renderer_end_streaming(renderer);\n')
    for phase in ('BEGIN', 'END'):
        messages = (f'        IMFTransform_ProcessMessage(renderer->mixer, MFT_MESSAGE_NOTIFY_{phase}_STREAMING, 0);\n'
                    f'        IMFVideoPresenter_ProcessMessage(renderer->presenter, MFVP_MESSAGE_{phase}STREAMING, 0);')
        text = once(text, messages, f'        video_renderer_{phase.lower()}_streaming(renderer);')
    text = once(text, 'if (renderer->state == EVR_STATE_RUNNING ||\n            renderer->state == EVR_STATE_PAUSED)',
                'if (renderer->state == EVR_STATE_RUNNING || renderer->state == EVR_STATE_PAUSED\n'
                '            || (renderer->flags & EVR_STREAMING))')
    text = once(text, 'stream->flags &= ~(EVR_STREAM_PREROLLED | EVR_STREAM_SAMPLE_NEEDED);',
                'stream->flags &= ~(EVR_STREAM_PREROLLING | EVR_STREAM_PREROLLED | EVR_STREAM_SAMPLE_NEEDED);')
    anchor = 'static void video_renderer_release_presenter_services('
    return once(text, anchor, HELPERS + '\n\n' + anchor)


def fence(text):
    if NEW_WAIT in text or 'glClientWaitSync' not in text:
        return text
    if OLD_WAIT not in text and '~(GLuint64)0 >> 1' not in text:
        return text
    text = once(text, OLD_WAIT, NEW_WAIT)
    return text.replace("                /* We don't expect a timeout for a ~292 year wait */\n", '')


def main(root):
    changes = {}
    for revision, name, transform in [('7f6cee7b', 'dlls/mf/evr.c', evr),
                                      ('b9564dd0', 'dlls/wined3d/query.c', fence)]:
        path = root / name
        if not path.is_file():
            print(f'[{revision}] skipped missing {name}')
            continue
        original = path.read_text(encoding='utf-8')
        result = transform(original)
        if result != original:
            changes[path] = result, revision
        else:
            print(f'[{revision}] already applied or not applicable to {name}')
    for path, (result, revision) in changes.items():
        path.write_text(result, encoding='utf-8')
        print(f'[{revision}] applied {path}')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
