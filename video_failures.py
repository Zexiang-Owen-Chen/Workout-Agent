MAX_VIDEO_MIB = 100

FAILURE_MESSAGES = {
    "download_timeout": (
        "The video download timed out. "
        "Please try sending a shorter clip."
    ),
    "media_unavailable": (
        "The video attachment is no longer accessible. "
        "Please resend the video."
    ),
    "download_failed": (
        "I couldn't download your video. "
        "Please try sending it again."
    ),
    "untrusted_source": (
        "The video could not be accessed securely. "
        "Please resend it as a video attachment."
    ),
    "unsupported_format": (
        "The video format could not be processed. "
        "Please send an MP4 or MOV video."
    ),
    "invalid_size": (
        "The video is empty or has an invalid file size. "
        "Please export it again and resend it."
    ),
    "file_too_large": (
        "The video exceeds the supported file size limit. "
        "Please shorten or compress it before resending."
    ),
    "analysis_timeout": (
        "The video took too long to analyse. "
        "Please send a shorter clip."
    ),
    "analysis_failed": (
        "I couldn't reliably analyse this video. "
        "Please try a clearer side-view clip "
        "with your whole body visible."
    ),
    "expired": (
        "Your video expired before analysis could finish. "
        "Please resend it so I can try again."
    ),
    "interrupted": (
        "The video analysis was interrupted and could "
        "not be completed after retrying. "
        "Please resend the video."
    ),
}


def failure_message(code):

    return FAILURE_MESSAGES.get(
        code,
        FAILURE_MESSAGES["analysis_failed"],
    )
