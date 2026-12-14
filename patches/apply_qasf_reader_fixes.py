#!/usr/bin/env python3
# Apply the four QASF reader fixes following DWProton 29117061.
from pathlib import Path
import re
import sys

TOP_DOWN = '/* Prefer top-down RGB32 for renderers that copy scanlines directly. Offer\n * the original bottom-up DIB immediately afterwards as a fallback. */\nstatic BOOL asf_can_offer_top_down(const AM_MEDIA_TYPE *mt)\n{\n    const VIDEOINFOHEADER *info = (const VIDEOINFOHEADER *)mt->pbFormat;\n\n    return IsEqualGUID(&mt->majortype, &MEDIATYPE_Video)\n            && IsEqualGUID(&mt->subtype, &MEDIASUBTYPE_RGB32)\n            && IsEqualGUID(&mt->formattype, &FORMAT_VideoInfo)\n            && info && mt->cbFormat >= sizeof(*info)\n            && info->bmiHeader.biCompression == BI_RGB && info->bmiHeader.biBitCount == 32\n            && info->bmiHeader.biHeight > 0;\n}\n\nstatic void asf_stream_find_rgb32(struct asf_stream *stream)\n{\n    struct asf_reader *filter = asf_reader_from_asf_stream(stream);\n    DWORD i, count;\n\n    if (FAILED(IWMReader_GetOutputFormatCount(filter->reader, stream->index, &count)))\n        return;\n\n    for (i = 0; i < count; ++i)\n    {\n        AM_MEDIA_TYPE mt = {0};\n        BOOL found;\n\n        if (asf_stream_get_reader_type(&stream->source.pin, i, &mt) != S_OK)\n            continue;\n        found = asf_can_offer_top_down(&mt);\n        FreeMediaType(&mt);\n        if (found)\n        {\n            stream->top_down_index = i;\n            break;\n        }\n    }\n}\n\nstatic HRESULT asf_stream_get_media_type(struct strmbase_pin *iface, unsigned int index, AM_MEDIA_TYPE *mt)\n{\n    struct asf_stream *stream = impl_from_strmbase_pin(iface);\n    DWORD extra = stream->top_down_index;\n    HRESULT hr;\n\n    hr = asf_stream_get_reader_type(iface, index > extra ? index - 1 : index, mt);\n    if (hr == S_OK && extra != MAXDWORD && index == extra && asf_can_offer_top_down(mt))\n    {\n        VIDEOINFOHEADER *info = (VIDEOINFOHEADER *)mt->pbFormat;\n\n        info->bmiHeader.biHeight = -info->bmiHeader.biHeight;\n    }\n    return hr;\n}\n\n'
AUDIO_DELIVERY = 'static void asf_set_audio_delivery(struct asf_reader *filter, IWMReaderAdvanced2 *reader,\n        DWORD output, const AM_MEDIA_TYPE *mt)\n{\n    DWORD advance = 100;\n    HRESULT hr;\n\n    if (!filter->native_wmvcore || !filter->filter.clock || !IsEqualGUID(&mt->majortype, &MEDIATYPE_Audio)\n            || (!IsEqualGUID(&mt->subtype, &MEDIASUBTYPE_PCM) && !IsEqualGUID(&mt->subtype, &MEDIASUBTYPE_IEEE_FLOAT)))\n        return;\n\n    /* Give the renderer some headroom between large PCM samples without\n     * changing their presentation times. Older readers may reject the hint. */\n    hr = IWMReaderAdvanced2_SetOutputSetting(reader, output, L"EarlyDataDelivery",\n            WMT_TYPE_DWORD, (BYTE *)&advance, sizeof(advance));\n    TRACE("EarlyDataDelivery %lu ms for output %lu, hr %#lx.\\n", advance, output, hr);\n}\n\n'
NATIVE_WMVCORE = '/* Match the builtin image marker used by the Wine loader. */\nstatic BOOL asf_native_wmvcore(void)\n{\n    static const char signature[] = "Wine builtin DLL";\n    const IMAGE_DOS_HEADER *dos = (const IMAGE_DOS_HEADER *)GetModuleHandleW(L"wmvcore.dll");\n\n    return dos && (dos->e_lfanew < (LONG)(sizeof(*dos) + sizeof(signature))\n            || memcmp(dos + 1, signature, sizeof(signature)) != 0);\n}\n\n'


def replace_once(text, old, new, label):
    if text.count(old) != 1:
        raise ValueError(f'Unexpected {label}: expected 1 match, got {text.count(old)}')
    return text.replace(old, new, 1)


def main(root):
    path = root / 'dlls/qasf/asfreader.c'
    if not path.is_file():
        print('[qasf-reader] SKIP: missing dlls/qasf/asfreader.c')
        return
    text = path.read_text(encoding='utf-8')
    if 'asf_stream_init_compressed_type' not in text or 'asf_is_decoded_type' not in text:
        print('[qasf-reader] SKIP: 29117061 decoded type guard not applied')
        return
    if 'asf_stream_find_rgb32' in text:
        if all(m in text for m in ('asf_set_audio_delivery', 'asf_native_wmvcore',
                'GetActualDataLength(impl->sample)', 'filter->start_position')):
            print('[qasf-reader] QASF reader fixes already applied')
            return
        raise ValueError('Partially applied QASF reader fixes')

    text = replace_once(text,
            '    *size = IMediaSample_GetSize(impl->sample);\n    return IMediaSample_GetPointer(impl->sample, data);',
            '    *size = IMediaSample_GetActualDataLength(impl->sample);\n    return IMediaSample_GetPointer(impl->sample, data);',
            'buffer_GetBufferAndLength')
    text = replace_once(text, '    AM_MEDIA_TYPE compressed_mt;\n};',
            '    AM_MEDIA_TYPE compressed_mt;\n    DWORD top_down_index;\n};', 'asf_stream fields')
    text = replace_once(text, '    IWMReader *reader;\n\n    UINT stream_count;',
            '    IWMReader *reader;\n\n    BOOL native_wmvcore;\n    LONGLONG start_position;\n    UINT stream_count;', 'asf_reader fields')

    old_sig = 'static HRESULT asf_stream_get_media_type(struct strmbase_pin *iface, unsigned int index, AM_MEDIA_TYPE *media_type)'
    text = replace_once(text, old_sig, old_sig.replace('asf_stream_get_media_type', 'asf_stream_get_reader_type'), 'reader type signature')
    text = replace_once(text, 'static HRESULT asf_stream_query_interface',
            TOP_DOWN + 'static HRESULT asf_stream_query_interface', 'top-down helpers')

    sig = 'static HRESULT WINAPI media_seeking_ChangeCurrent(IMediaSeeking *iface)'
    start = text.index(sig)
    end = text.index('\n}\n', start) + 3
    func = text[start:end]
    trace = '    TRACE("iface %p.\\n", iface);\n'
    defer = """
    /* A stopped filter has no committed allocators. Defer the seek until
     * init_stream has committed the pins and selected the reader outputs. */
    EnterCriticalSection(&filter->filter.filter_cs);
    if (filter->filter.state == State_Stopped)
    {
        filter->start_position = seek->llCurrent;
        LeaveCriticalSection(&filter->filter.filter_cs);
        return S_OK;
    }
    LeaveCriticalSection(&filter->filter.filter_cs);
"""
    if 'filter->start_position = seek->llCurrent' not in func:
        func = replace_once(func, trace, trace + defer, 'stopped seek')
    text = text[:start] + func + text[end:]

    text = replace_once(text, 'static HRESULT asf_reader_init_stream(struct strmbase_filter *iface)',
            AUDIO_DELIVERY + 'static HRESULT asf_reader_init_stream(struct strmbase_filter *iface)', 'audio delivery helper')

    sig = 'static HRESULT asf_reader_init_stream(struct strmbase_filter *iface)'
    start = text.index(sig)
    end = text.index('\n}\n', start) + 3
    func = text[start:end]
    if 'asf_set_audio_delivery(filter' not in func:
        func = replace_once(func, '        if (FAILED(hr = IPin_NewSegment(',
                '        if (!compressed)\n            asf_set_audio_delivery(filter, reader_advanced, i, &stream->source.pin.mt);\n\n        if (FAILED(hr = IPin_NewSegment(', 'audio delivery call')
    func = func.replace('IPin_NewSegment(stream->source.pin.peer, 0, 0, 1)',
            'IPin_NewSegment(stream->source.pin.peer, filter->start_position, stream->seek.llStop, stream->seek.dRate)')
    func = func.replace('IPin_NewSegment(stream->source.pin.peer, stream->seek.llCurrent, stream->seek.llStop, stream->seek.dRate)',
            'IPin_NewSegment(stream->source.pin.peer, filter->start_position, stream->seek.llStop, stream->seek.dRate)')
    func = replace_once(func, 'asf_reader_start_stream(filter, 0, 0, 1.0)',
            'asf_reader_start_stream(filter, filter->start_position, 0, 1.0)', 'deferred start position')
    text = text[:start] + func + text[end:]

    sig = 'static HRESULT asf_reader_cleanup_stream(struct strmbase_filter *iface)'
    start = text.index(sig)
    end = text.index('\n}\n', start) + 3
    func = text[start:end]
    trace = '    TRACE("iface %p\\n", iface);\n'
    if 'filter->start_position = 0;' not in func:
        func = replace_once(func, trace + '\n', trace + '\n    filter->start_position = 0;\n', 'cleanup position reset')
    text = text[:start] + func + text[end:]

    sig = 'static HRESULT WINAPI reader_callback_OnStatus(IWMReaderCallback *iface, WMT_STATUS status, HRESULT result,'
    start = text.index(sig)
    end = text.index('\n}\n', start) + 3
    func = text[start:end]
    pattern = re.compile(r'([ \t]*)if \(FAILED\(hr = asf_stream_get_media_type\(&stream->source\.pin, 0, &stream_media_type\)\)\)')
    matches = list(pattern.finditer(func))
    if len(matches) != 1:
        raise ValueError(f'Unexpected OnStatus media type call: {len(matches)}')
    m = matches[0]
    indent = m.group(1) or ' ' * 16
    func = func[:m.start()] + (indent + 'stream->top_down_index = MAXDWORD;\n' + indent +
            'if (FAILED(hr = asf_stream_get_reader_type(&stream->source.pin, 0, &stream_media_type)))') + func[m.end():]

    native_block = """                    /* Native readers may accept a synthetic negative height but still
                     * deliver bottom-up pixels. Keep their advertised formats. */
                    if (!filter->native_wmvcore)
                        asf_stream_find_rgb32(stream);

"""
    if 'sgi = getenv("SteamGameId")' in func:
        king = '                    /* King of Fighters XIII requests the WMV decoder filter pins by name'
        func = replace_once(func, king, native_block + king, 'native format guard')
    else:
        pat = re.compile(r'([ \t]*)if \(IsEqualGUID\(&stream_media_type\.majortype, &MEDIATYPE_Video\)\)\n[ \t]*swprintf\(name, ARRAY_SIZE\(name\), L"Raw Video %u", stream->index\);\n')
        ms = list(pat.finditer(func))
        if len(ms) != 1:
            raise ValueError(f'Unexpected OnStatus video branch: {len(ms)}')
        m = ms[0]
        ind = m.group(1)
        repl = (ind + 'if (IsEqualGUID(&stream_media_type.majortype, &MEDIATYPE_Video))\n' + ind + '{\n' +
                native_block + ind + '    swprintf(name, ARRAY_SIZE(name), L"Raw Video %u", stream->index);\n' + ind + '}\n')
        func = func[:m.start()] + repl + func[m.end():]
    text = text[:start] + func + text[end:]

    text = replace_once(text, 'HRESULT asf_reader_create(IUnknown *outer, IUnknown **out)',
            NATIVE_WMVCORE + 'HRESULT asf_reader_create(IUnknown *outer, IUnknown **out)', 'native wmvcore helper')
    old = """    if (FAILED(hr = WMCreateReader(NULL, 0, &object->reader)))
    {
        free(object);
        return hr;
    }
"""
    new = old + """    object->native_wmvcore = asf_native_wmvcore();
    TRACE("Using %s WMVCore.\\n", object->native_wmvcore ? "native" : "builtin");
"""
    text = replace_once(text, old, new, 'native wmvcore detection call')

    path.write_text(text, encoding='utf-8')
    print('[qasf-reader] QASF reader fixes applied')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
