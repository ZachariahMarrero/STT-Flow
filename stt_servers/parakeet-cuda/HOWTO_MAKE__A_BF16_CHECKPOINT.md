# BF16 checkpoint conversion

The server supports loading the model in BF16 via the `MODEL_DTYPE=bfloat16`
env var (set in docker-compose.yml). This halves GPU VRAM usage from ~6 GB
to ~3 GB with minimal quality impact.

Before enabling BF16, you need to convert and save the FP32 checkpoint:

```bash
docker exec -it stt-parakeet python3 -c "
import torch
import nemo.collections.asr as nemo_asr
from collections import Counter

model = nemo_asr.models.ASRModel.restore_from(
    '/root/.cache/huggingface/hub/models--nvidia--parakeet-tdt-0.6b-v2'
    '/snapshots/ae9ad07059c7c739ffaf932226a8fe64ae2620b0'
    '/parakeet-tdt-0.6b-v2.nemo',
    map_location='cpu',
)
model = model.bfloat16().eval()

dtypes = Counter(p.dtype for p in model.parameters())
print('Dtypes:', dtypes)
assert all(p.dtype == torch.bfloat16 for p in model.parameters()), 'Conversion failed!'

model.save_to('/root/.cache/huggingface/hub/parakeet-tdt-0.6b-v2-bf16.nemo')
print('Saved BF16 checkpoint')
"
```

Then set `MODEL_DTYPE=bfloat16` in docker-compose.yml and restart.

The snapshot hash (`ae9ad070...`) may differ between installations. Find yours with:

```bash
docker exec stt-parakeet find /root/.cache/huggingface -name '*.nemo'
```
