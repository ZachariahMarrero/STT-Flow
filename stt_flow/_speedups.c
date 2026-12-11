#include <stdint.h>

void resample(float *out, const float *src, int n_frames, int target_frames, int channels) {
    double scale = (double)(n_frames - 1) / (target_frames - 1);
    int last_src = n_frames - 1;
    int last_tgt = target_frames - 1;
    for (int c = 0; c < channels; c++) {
        for (int t = 0; t < last_tgt; t++) {
            double pos = t * scale;
            int idx = (int)pos;
            double frac = pos - idx;
            int off = c + idx * channels;
            out[c + t * channels] = (float)(src[off] + (src[off + channels] - src[off]) * frac);
        }
        out[c + last_tgt * channels] = src[c + last_src * channels];
    }
}

void resample_seq(float *out, const float *src, int n_frames, int target_frames, int channels) {
    double scale = (double)(n_frames - 1) / (target_frames - 1);
    int last_src = n_frames - 1;
    int last_tgt = target_frames - 1;
    for (int t = 0; t < last_tgt; t++) {
        double pos = t * scale;
        int idx = (int)pos;
        double frac = pos - idx;
        int base = idx * channels;
        for (int c = 0; c < channels; c++) {
            out[t * channels + c] = (float)(src[base + c] + (src[base + channels + c] - src[base + c]) * frac);
        }
    }
    for (int c = 0; c < channels; c++) {
        out[last_tgt * channels + c] = src[last_src * channels + c];
    }
}

void encode_wav(short *out, const float *src, int n) {
    for (int i = 0; i < n; i++) {
        float s = src[i] * 32767.0f;
        if (s < -32768.0f)      s = -32768.0f;
        else if (s > 32767.0f)  s = 32767.0f;
        out[i] = (short)s;
    }
}
