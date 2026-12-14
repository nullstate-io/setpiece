/* bsdf.c - principled layered BSDF + subsurface scattering.            owner: bsdf
 *
 * Contract (setpiece.h): directions are unit and point away from the surface; eval returns f * |cos(wi,N)| and the
 * solid-angle pdf sp_bsdf_sample would have used; sample returns weight = f*cos/pdf. Sampled-only lobes are flagged
 * SP_LOBE_SPECULAR (the integrator then skips MIS), refraction adds SP_LOBE_TRANSMIT.
 *
 * Layer stack, top to bottom (every term reciprocal, energy <= 1, verified by tests/bsdf_tests.c):
 *   sheen      f = sheen*tint*c*((1-mu_o)^k + (1-mu_i)^k)/(2 pi): analytic albedo E_sh(mu) <= sheen, layers below are
 *              attenuated by (1-E_sh(mu_o))(1-E_sh(mu_i)).
 *   clearcoat  isotropic GGX, ior 1.5 (Schlick F0 0.04); base attenuated by (1-cc*F(mu_o))(1-cc*F(mu_i)).
 *   base       metallic * metal + (1-metallic) * [ transmission * glass + (1-transmission) * (specular + diffuse) ]
 *     specular GGX (anisotropic, VNDF sampling) + Kulla-Conty multiple-scattering lobe from tabulated directional albedo,
 *              so a white rough metal reflects 100 %. Metal Fresnel: F82-tint (F0 = base, edge colour = specular_tint).
 *              Dielectric Fresnel: Schlick from ior, times specular * specular_tint.
 *     diffuse  Lambert coupled to the specular layer: base/pi * (1-Es(mu_o))(1-Es(mu_i))/(1-Es_avg), times (1-subsurface).
 *     glass    exact dielectric Fresnel. roughness < 0.02: delta reflect/refract. Rougher: Walter et al. microfacet
 *              interface sampled through the visible-normal distribution. Reflection seen from outside is part of the
 *              evaluable GGX lobe (next-event estimation finds highlights on frosted glass); refraction and everything
 *              seen from inside the glass is sampled-only and flagged SP_LOBE_SPECULAR; those sampled-only events carry
 *              no shadowing-masking loss (masked energy is assumed to re-scatter), so rough glass keeps its energy.
 *              Transmission is tinted by
 *              sqrt(base) per interface (base after in + out). Throughput carries basic radiance L/n^2, which is
 *              invariant along a path: the 1/eta^2 factors of entering and leaving cancel for every path whose two ends are
 *              in air, so they are left out (define SP_GLASS_RADIANCE_SCALE=1 to apply them per interface).
 *     thin-walled (MatSample.thin_walled): no bend, both interfaces folded into one event: R' = 2R/(1+R).
 *   thin film  (thin_film nm, thin_film_ior) replaces the Fresnel term of metal, dielectric and glass by the Airy
 *              reflectance of air | film | substrate, integrated over 16 wavelengths into linear sRGB. Energy removed from
 *              reflection goes into transmission (glass) or the diffuse layer.
 * Subsurface: sp_sss_sample, Christensen-Burley normalized diffusion, see the comment there. */
#include "setpiece.h"

#ifndef SP_GLASS_RADIANCE_SCALE
#define SP_GLASS_RADIANCE_SCALE 0
#endif

/* ---- generated tables (tests/bsdf_gen_tables.c): GGX albedo split for Schlick Fresnel, E = F0*A + F90*B; row = sqrt(alpha), col = mu ---- */
#define ALB_NR 16
#define ALB_NM 32
static const float ALB_A[ALB_NR][ALB_NM] = {
  {0.0198f,0.1512f,0.2836f,0.3989f,0.4988f,0.5850f,0.6589f,0.7219f,0.7752f,0.8200f,0.8573f,0.8882f,0.9135f,0.9340f,0.9504f,0.9634f,0.9735f,0.9812f,0.9870f,0.9913f,0.9944f,0.9965f,0.9979f,0.9989f,0.9994f,0.9997f,0.9999f,1.0000f,1.0000f,1.0000f,1.0000f,1.0000f},
  {0.0645f,0.1584f,0.2868f,0.4006f,0.4998f,0.5856f,0.6592f,0.7220f,0.7752f,0.8200f,0.8573f,0.8881f,0.9134f,0.9339f,0.9503f,0.9633f,0.9734f,0.9811f,0.9870f,0.9912f,0.9943f,0.9965f,0.9979f,0.9988f,0.9994f,0.9997f,0.9999f,0.9999f,1.0000f,1.0000f,1.0000f,1.0000f},
  {0.2183f,0.2163f,0.3125f,0.4148f,0.5081f,0.5903f,0.6617f,0.7231f,0.7753f,0.8194f,0.8564f,0.8870f,0.9122f,0.9327f,0.9491f,0.9621f,0.9723f,0.9802f,0.9861f,0.9905f,0.9936f,0.9958f,0.9973f,0.9983f,0.9989f,0.9993f,0.9995f,0.9996f,0.9996f,0.9996f,0.9997f,0.9997f},
  {0.3766f,0.3431f,0.3814f,0.4517f,0.5280f,0.6005f,0.6660f,0.7236f,0.7735f,0.8161f,0.8521f,0.8822f,0.9072f,0.9277f,0.9443f,0.9576f,0.9681f,0.9762f,0.9825f,0.9872f,0.9906f,0.9931f,0.9949f,0.9961f,0.9968f,0.9974f,0.9977f,0.9979f,0.9981f,0.9982f,0.9982f,0.9983f},
  {0.5135f,0.4825f,0.4863f,0.5192f,0.5671f,0.6202f,0.6730f,0.7224f,0.7671f,0.8065f,0.8407f,0.8700f,0.8947f,0.9153f,0.9323f,0.9461f,0.9573f,0.9662f,0.9732f,0.9786f,0.9828f,0.9859f,0.9882f,0.9899f,0.9911f,0.9920f,0.9927f,0.9932f,0.9935f,0.9938f,0.9941f,0.9943f},
  {0.6243f,0.5997f,0.5915f,0.6012f,0.6239f,0.6547f,0.6894f,0.7252f,0.7601f,0.7927f,0.8225f,0.8490f,0.8723f,0.8924f,0.9096f,0.9240f,0.9361f,0.9461f,0.9542f,0.9608f,0.9661f,0.9703f,0.9736f,0.9763f,0.9783f,0.9800f,0.9813f,0.9824f,0.9833f,0.9841f,0.9847f,0.9853f},
  {0.7105f,0.6890f,0.6769f,0.6753f,0.6823f,0.6961f,0.7144f,0.7356f,0.7582f,0.7810f,0.8032f,0.8243f,0.8437f,0.8614f,0.8772f,0.8912f,0.9034f,0.9140f,0.9230f,0.9307f,0.9373f,0.9428f,0.9474f,0.9513f,0.9546f,0.9573f,0.9597f,0.9617f,0.9635f,0.9651f,0.9664f,0.9677f},
  {0.7756f,0.7538f,0.7392f,0.7316f,0.7297f,0.7326f,0.7392f,0.7488f,0.7603f,0.7732f,0.7868f,0.8006f,0.8142f,0.8274f,0.8398f,0.8514f,0.8620f,0.8718f,0.8806f,0.8885f,0.8955f,0.9018f,0.9074f,0.9124f,0.9168f,0.9207f,0.9242f,0.9273f,0.9301f,0.9327f,0.9350f,0.9371f},
  {0.8237f,0.7990f,0.7812f,0.7693f,0.7617f,0.7576f,0.7565f,0.7577f,0.7609f,0.7657f,0.7716f,0.7784f,0.7857f,0.7933f,0.8010f,0.8087f,0.8162f,0.8235f,0.8305f,0.8371f,0.8433f,0.8491f,0.8546f,0.8597f,0.8644f,0.8688f,0.8730f,0.8768f,0.8804f,0.8838f,0.8870f,0.8899f},
  {0.8588f,0.8293f,0.8072f,0.7910f,0.7788f,0.7697f,0.7630f,0.7583f,0.7554f,0.7540f,0.7538f,0.7546f,0.7563f,0.7586f,0.7615f,0.7647f,0.7683f,0.7721f,0.7760f,0.7800f,0.7841f,0.7881f,0.7921f,0.7960f,0.7999f,0.8037f,0.8074f,0.8110f,0.8145f,0.8179f,0.8213f,0.8245f},
  {0.8841f,0.8482f,0.8209f,0.8002f,0.7835f,0.7699f,0.7587f,0.7494f,0.7418f,0.7355f,0.7305f,0.7266f,0.7235f,0.7213f,0.7197f,0.7188f,0.7183f,0.7184f,0.7188f,0.7196f,0.7206f,0.7219f,0.7235f,0.7252f,0.7270f,0.7290f,0.7311f,0.7334f,0.7357f,0.7380f,0.7404f,0.7429f},
  {0.9020f,0.8587f,0.8254f,0.7996f,0.7784f,0.7605f,0.7451f,0.7317f,0.7201f,0.7099f,0.7009f,0.6930f,0.6860f,0.6799f,0.6746f,0.6699f,0.6659f,0.6624f,0.6594f,0.6569f,0.6547f,0.6530f,0.6516f,0.6505f,0.6498f,0.6492f,0.6490f,0.6489f,0.6491f,0.6495f,0.6500f,0.6507f},
  {0.9146f,0.8629f,0.8230f,0.7917f,0.7657f,0.7434f,0.7240f,0.7068f,0.6915f,0.6777f,0.6653f,0.6540f,0.6438f,0.6344f,0.6258f,0.6180f,0.6108f,0.6043f,0.5983f,0.5927f,0.5877f,0.5831f,0.5789f,0.5750f,0.5715f,0.5684f,0.5655f,0.5629f,0.5606f,0.5586f,0.5567f,0.5551f},
  {0.9233f,0.8625f,0.8154f,0.7783f,0.7474f,0.7207f,0.6973f,0.6764f,0.6577f,0.6407f,0.6251f,0.6109f,0.5977f,0.5856f,0.5743f,0.5638f,0.5541f,0.5450f,0.5364f,0.5285f,0.5210f,0.5139f,0.5073f,0.5011f,0.4953f,0.4898f,0.4846f,0.4798f,0.4752f,0.4709f,0.4668f,0.4630f},
  {0.9290f,0.8586f,0.8040f,0.7610f,0.7250f,0.6939f,0.6666f,0.6422f,0.6203f,0.6003f,0.5819f,0.5651f,0.5495f,0.5350f,0.5215f,0.5088f,0.4970f,0.4859f,0.4754f,0.4655f,0.4561f,0.4473f,0.4389f,0.4309f,0.4233f,0.4161f,0.4093f,0.4027f,0.3965f,0.3905f,0.3848f,0.3794f},
  {0.9326f,0.8521f,0.7898f,0.7408f,0.6998f,0.6645f,0.6334f,0.6057f,0.5808f,0.5581f,0.5373f,0.5182f,0.5005f,0.4841f,0.4688f,0.4545f,0.4411f,0.4285f,0.4166f,0.4054f,0.3948f,0.3847f,0.3752f,0.3661f,0.3575f,0.3492f,0.3413f,0.3338f,0.3266f,0.3198f,0.3132f,0.3068f},
};
static const float ALB_B[ALB_NR][ALB_NM] = {
  {0.9802f,0.8488f,0.7164f,0.6011f,0.5012f,0.4150f,0.3411f,0.2781f,0.2248f,0.1800f,0.1427f,0.1118f,0.0865f,0.0660f,0.0496f,0.0366f,0.0265f,0.0188f,0.0130f,0.0087f,0.0056f,0.0035f,0.0021f,0.0011f,0.0006f,0.0003f,0.0001f,0.0000f,0.0000f,0.0000f,0.0000f,0.0000f},
  {0.8294f,0.8302f,0.7105f,0.5982f,0.4995f,0.4140f,0.3405f,0.2777f,0.2246f,0.1799f,0.1426f,0.1118f,0.0865f,0.0660f,0.0496f,0.0367f,0.0266f,0.0188f,0.0130f,0.0087f,0.0056f,0.0035f,0.0021f,0.0012f,0.0006f,0.0003f,0.0001f,0.0000f,0.0000f,0.0000f,0.0000f,0.0000f},
  {0.7383f,0.6906f,0.6456f,0.5649f,0.4804f,0.4024f,0.3332f,0.2732f,0.2218f,0.1783f,0.1418f,0.1114f,0.0865f,0.0662f,0.0499f,0.0370f,0.0269f,0.0191f,0.0133f,0.0089f,0.0058f,0.0036f,0.0022f,0.0012f,0.0006f,0.0003f,0.0001f,0.0000f,0.0000f,0.0000f,0.0000f,0.0000f},
  {0.6026f,0.5526f,0.5178f,0.4747f,0.4208f,0.3633f,0.3076f,0.2565f,0.2111f,0.1716f,0.1378f,0.1093f,0.0856f,0.0661f,0.0502f,0.0376f,0.0276f,0.0198f,0.0139f,0.0095f,0.0063f,0.0040f,0.0025f,0.0014f,0.0008f,0.0004f,0.0002f,0.0001f,0.0000f,0.0000f,0.0000f,0.0000f},
  {0.4738f,0.4380f,0.4031f,0.3704f,0.3355f,0.2980f,0.2597f,0.2223f,0.1872f,0.1554f,0.1272f,0.1026f,0.0817f,0.0641f,0.0496f,0.0377f,0.0282f,0.0206f,0.0148f,0.0104f,0.0071f,0.0047f,0.0030f,0.0018f,0.0011f,0.0006f,0.0003f,0.0002f,0.0001f,0.0000f,0.0000f,0.0000f},
  {0.3663f,0.3394f,0.3105f,0.2833f,0.2568f,0.2304f,0.2041f,0.1783f,0.1536f,0.1304f,0.1092f,0.0901f,0.0733f,0.0588f,0.0465f,0.0362f,0.0277f,0.0208f,0.0153f,0.0111f,0.0078f,0.0054f,0.0036f,0.0023f,0.0014f,0.0009f,0.0005f,0.0003f,0.0001f,0.0001f,0.0000f,0.0000f},
  {0.2814f,0.2599f,0.2367f,0.2148f,0.1940f,0.1741f,0.1550f,0.1367f,0.1193f,0.1030f,0.0878f,0.0740f,0.0615f,0.0505f,0.0409f,0.0326f,0.0256f,0.0198f,0.0150f,0.0112f,0.0082f,0.0058f,0.0040f,0.0027f,0.0018f,0.0011f,0.0007f,0.0004f,0.0002f,0.0001f,0.0000f,0.0000f},
  {0.2164f,0.1986f,0.1798f,0.1623f,0.1460f,0.1307f,0.1163f,0.1029f,0.0903f,0.0786f,0.0678f,0.0579f,0.0489f,0.0409f,0.0337f,0.0275f,0.0221f,0.0175f,0.0137f,0.0105f,0.0079f,0.0058f,0.0042f,0.0030f,0.0020f,0.0013f,0.0008f,0.0005f,0.0003f,0.0002f,0.0001f,0.0000f},
  {0.1677f,0.1525f,0.1370f,0.1230f,0.1100f,0.0981f,0.0871f,0.0770f,0.0677f,0.0591f,0.0512f,0.0441f,0.0376f,0.0318f,0.0266f,0.0221f,0.0181f,0.0146f,0.0117f,0.0092f,0.0071f,0.0054f,0.0040f,0.0029f,0.0021f,0.0014f,0.0009f,0.0006f,0.0004f,0.0002f,0.0001f,0.0000f},
  {0.1316f,0.1183f,0.1053f,0.0938f,0.0834f,0.0740f,0.0655f,0.0577f,0.0507f,0.0443f,0.0385f,0.0332f,0.0285f,0.0243f,0.0205f,0.0172f,0.0142f,0.0117f,0.0095f,0.0076f,0.0060f,0.0047f,0.0035f,0.0027f,0.0019f,0.0014f,0.0009f,0.0006f,0.0004f,0.0002f,0.0001f,0.0000f},
  {0.1049f,0.0930f,0.0820f,0.0724f,0.0639f,0.0564f,0.0496f,0.0436f,0.0381f,0.0332f,0.0289f,0.0249f,0.0214f,0.0183f,0.0156f,0.0131f,0.0110f,0.0091f,0.0074f,0.0060f,0.0048f,0.0038f,0.0030f,0.0023f,0.0017f,0.0012f,0.0009f,0.0006f,0.0004f,0.0002f,0.0001f,0.0000f},
  {0.0851f,0.0744f,0.0647f,0.0566f,0.0495f,0.0434f,0.0379f,0.0331f,0.0289f,0.0251f,0.0218f,0.0188f,0.0161f,0.0138f,0.0117f,0.0099f,0.0083f,0.0069f,0.0057f,0.0047f,0.0038f,0.0030f,0.0024f,0.0019f,0.0014f,0.0010f,0.0008f,0.0005f,0.0003f,0.0002f,0.0001f,0.0000f},
  {0.0705f,0.0605f,0.0519f,0.0448f,0.0389f,0.0338f,0.0293f,0.0255f,0.0221f,0.0191f,0.0165f,0.0142f,0.0122f,0.0104f,0.0088f,0.0075f,0.0063f,0.0053f,0.0044f,0.0036f,0.0029f,0.0024f,0.0019f,0.0015f,0.0011f,0.0009f,0.0006f,0.0004f,0.0003f,0.0002f,0.0001f,0.0000f},
  {0.0597f,0.0501f,0.0423f,0.0361f,0.0309f,0.0266f,0.0229f,0.0198f,0.0170f,0.0147f,0.0126f,0.0108f,0.0092f,0.0079f,0.0067f,0.0057f,0.0048f,0.0040f,0.0033f,0.0027f,0.0022f,0.0018f,0.0014f,0.0011f,0.0009f,0.0007f,0.0005f,0.0004f,0.0002f,0.0002f,0.0001f,0.0000f},
  {0.0515f,0.0421f,0.0349f,0.0294f,0.0249f,0.0212f,0.0181f,0.0155f,0.0133f,0.0114f,0.0097f,0.0083f,0.0071f,0.0060f,0.0051f,0.0043f,0.0036f,0.0030f,0.0025f,0.0021f,0.0017f,0.0014f,0.0011f,0.0009f,0.0007f,0.0005f,0.0004f,0.0003f,0.0002f,0.0001f,0.0001f,0.0000f},
  {0.0453f,0.0361f,0.0293f,0.0243f,0.0203f,0.0171f,0.0145f,0.0123f,0.0104f,0.0089f,0.0075f,0.0064f,0.0054f,0.0046f,0.0039f,0.0033f,0.0027f,0.0023f,0.0019f,0.0016f,0.0013f,0.0010f,0.0008f,0.0007f,0.0005f,0.0004f,0.0003f,0.0002f,0.0002f,0.0001f,0.0001f,0.0000f},
};
static const float ALB_AAVG[ALB_NR] = {0.9524f,0.9523f,0.9523f,0.9507f,0.9458f,0.9341f,0.9137f,0.8831f,0.8414f,0.7901f,0.7307f,0.6658f,0.5983f,0.5311f,0.4665f,0.4063f};
static const float ALB_BAVG[ALB_NR] = {0.0476f,0.0475f,0.0462f,0.0431f,0.0383f,0.0324f,0.0265f,0.0211f,0.0165f,0.0127f,0.0098f,0.0075f,0.0058f,0.0045f,0.0035f,0.0028f};
/* 1 - E_avg of the white lobe, integrated exactly over the piecewise-linear table interpolant (keeps the ms lobe normalised) */
static const float ALB_OMEAVG[ALB_NR] = {0.000000f,0.000132f,0.001445f,0.005966f,0.015865f,0.033233f,0.059579f,0.095780f,0.141899f,0.197014f,0.259372f,0.326524f,0.395723f,0.464280f,0.529864f,0.590782f};
#define TF_NW 16
static const float TF_INVLAM[TF_NW] = {0.0025316f,0.0024096f,0.0022989f,0.0021978f,0.0021053f,0.0020202f,0.0019417f,0.0018692f,0.0018018f,0.0017391f,0.0016807f,0.0016260f,0.0015748f,0.0015267f,0.0014815f,0.0014388f};
static const float TF_RGB[3][TF_NW] = {
  {-0.00049f,0.01384f,0.03487f,0.01408f,-0.03495f,-0.08491f,-0.13402f,-0.11208f,0.02173f,0.21038f,0.36124f,0.36851f,0.22793f,0.08881f,0.02181f,0.00324f},
  {-0.00032f,-0.01217f,-0.04416f,-0.03032f,0.02231f,0.09815f,0.21664f,0.29783f,0.27042f,0.17624f,0.05887f,-0.01774f,-0.02566f,-0.00977f,-0.00088f,0.00056f},
  {0.00763f,0.08261f,0.36015f,0.38106f,0.22380f,0.06617f,0.00049f,-0.02942f,-0.03467f,-0.02847f,-0.01734f,-0.00754f,-0.00275f,-0.00110f,-0.00047f,-0.00016f},
};

#define ALPHA_MIN 1e-3f
#define GLASS_DELTA_ROUGHNESS 0.02f

static inline float sat(float x) { return x < 0 ? 0 : (x > 1 ? 1 : x); }
static inline float pow5(float x) { float x2 = x * x; return x2 * x2 * x; }
static inline v3 v3sat(v3 a) { return V3(sat(a.x), sat(a.y), sat(a.z)); }
static inline float v3avg(v3 a) { return (a.x + a.y + a.z) * (1.0f / 3.0f); }
static inline v3 v3one_minus(v3 a) { return V3(1 - a.x, 1 - a.y, 1 - a.z); }

typedef struct { float A, B, Aavg, Bavg, omE, omEavg; } Alb; /* omE = 1 - E of the white lobe */
static inline float ome_node(int j, float fr, int i) { return sp_mix(fmaxf(1 - ALB_A[j][i] - ALB_B[j][i], 0.0f), fmaxf(1 - ALB_A[j + 1][i] - ALB_B[j + 1][i], 0.0f), fr); }
static Alb alb_lookup(float mu, float alpha) {
    float r = sqrtf(sat(alpha)) * (ALB_NR - 1), m = sat(mu) * (ALB_NM - 1);
    int j = (int)r; if (j > ALB_NR - 2) j = ALB_NR - 2;
    int i = (int)m; if (i > ALB_NM - 2) i = ALB_NM - 2;
    float fr = r - j, fm = m - i;
    Alb o;
    o.A = sp_mix(sp_mix(ALB_A[j][i], ALB_A[j][i + 1], fm), sp_mix(ALB_A[j + 1][i], ALB_A[j + 1][i + 1], fm), fr);
    o.B = sp_mix(sp_mix(ALB_B[j][i], ALB_B[j][i + 1], fm), sp_mix(ALB_B[j + 1][i], ALB_B[j + 1][i + 1], fm), fr);
    o.Aavg = sp_mix(ALB_AAVG[j], ALB_AAVG[j + 1], fr); o.Bavg = sp_mix(ALB_BAVG[j], ALB_BAVG[j + 1], fr);
    o.omE = sp_mix(ome_node(j, fr, i), ome_node(j, fr, i + 1), fm); o.omEavg = sp_mix(ALB_OMEAVG[j], ALB_OMEAVG[j + 1], fr);
    return o;
}
/* draw mu with density 2 (1-E(mu)) mu / (1-E_avg): the exact shape of the Kulla-Conty multiple-scattering lobe */
static float sample_ms_mu(float alpha, float u) {
    float r = sqrtf(sat(alpha)) * (ALB_NR - 1); int j = (int)r; if (j > ALB_NR - 2) j = ALB_NR - 2;
    float fr = r - j, dm = 1.0f / (ALB_NM - 1), target = u * 0.5f * sp_mix(ALB_OMEAVG[j], ALB_OMEAVG[j + 1], fr), acc = 0, g0 = ome_node(j, fr, 0);
    for (int i = 0; i < ALB_NM - 1; i++) {
        float g1 = ome_node(j, fr, i + 1), m0 = i * dm, dg = g1 - g0, k1 = g0 * m0, k2 = 0.5f * (g0 * dm + dg * m0), k3 = dg * dm * (1.0f / 3);
        float cell = dm * (k1 + k2 + k3);
        if (acc + cell >= target || i == ALB_NM - 2) {
            float y = (target - acc) / dm, lo = 0, hi = 1;
            for (int k = 0; k < 18; k++) { float t = 0.5f * (lo + hi); if (t * (k1 + t * (k2 + t * k3)) < y) lo = t; else hi = t; }
            return m0 + dm * 0.5f * (lo + hi);
        }
        acc += cell; g0 = g1;
    }
    return 1.0f;
}

/* ---- microfacet distribution (anisotropic GGX, local frame z = normal) ---- */
static inline float ggx_d(v3 h, float ax, float ay) {
    float x = h.x / ax, y = h.y / ay, d = x * x + y * y + h.z * h.z;
    return 1.0f / (SP_PI * ax * ay * d * d + 1e-20f);
}
static inline float ggx_lambda(v3 w, float ax, float ay) {
    float z2 = fmaxf(w.z * w.z, 1e-10f), t = (ax * ax * w.x * w.x + ay * ay * w.y * w.y) / z2;
    return 0.5f * (sqrtf(1 + t) - 1);
}
/* visible normals (Heitz 2018) */
static v3 sample_vndf(v3 wo, float ax, float ay, float u1, float u2) {
    v3 vh = v3norm(V3(ax * wo.x, ay * wo.y, wo.z));
    float lensq = vh.x * vh.x + vh.y * vh.y;
    v3 T1 = lensq > 1e-12f ? v3scale(V3(-vh.y, vh.x, 0), 1.0f / sqrtf(lensq)) : V3(1, 0, 0), T2 = v3cross(vh, T1);
    float r = sqrtf(u1), phi = 2 * SP_PI * u2, t1 = r * cosf(phi), t2 = r * sinf(phi), s = 0.5f * (1 + vh.z);
    t2 = (1 - s) * sqrtf(fmaxf(0.0f, 1 - t1 * t1)) + s * t2;
    v3 nh = v3add(v3add(v3scale(T1, t1), v3scale(T2, t2)), v3scale(vh, sqrtf(fmaxf(0.0f, 1 - t1 * t1 - t2 * t2))));
    return v3norm(V3(ax * nh.x, ay * nh.y, fmaxf(1e-6f, nh.z)));
}

/* ---- Fresnel ---- */
static float fresnel_dielectric(float cosi, float eta) { /* eta = n_t / n_i, unpolarised */
    cosi = sat(cosi);
    float sint2 = (1 - cosi * cosi) / (eta * eta);
    if (sint2 >= 1) return 1;
    float cost = sqrtf(1 - sint2);
    float rs = (cosi - eta * cost) / (cosi + eta * cost), rp = (eta * cosi - cost) / (eta * cosi + cost);
    return 0.5f * (rs * rs + rp * rp);
}
/* Airy reflectance of a single film: medium n0 (incidence cosine c0) | film n1 (cosine c1) | substrate with amplitude
   coefficients r12 (s and p, per RGB band so metals keep their colour). Averaged over TF_NW wavelengths into linear sRGB. */
static v3 airy(float c0, float n0, float n1, float c1, float d_nm, v3 r12s, v3 r12p, int uniform) {
    float rs01 = (n0 * c0 - n1 * c1) / (n0 * c0 + n1 * c1 + 1e-9f), rp01 = (n1 * c0 - n0 * c1) / (n1 * c0 + n0 * c1 + 1e-9f);
    float opd = 4 * SP_PI * n1 * d_nm * c1;
    v3 R = V3(0, 0, 0);
    for (int k = 0; k < TF_NW; k++) {
        float cd = cosf(opd * TF_INVLAM[k]), rs12 = r12s.x, rp12 = r12p.x;
        if (!uniform) { /* blue 450 nm -> green 550 nm -> red 610 nm */
            float lam = 1.0f / TF_INVLAM[k], tb = sat((lam - 450) * 0.01f), tr = sat((lam - 550) * (1.0f / 60));
            rs12 = sp_mix(sp_mix(r12s.z, r12s.y, tb), r12s.x, tr); rp12 = sp_mix(sp_mix(r12p.z, r12p.y, tb), r12p.x, tr);
        }
        float as = rs01 * rs12, ap = rp01 * rp12;
        float Rs = (rs01 * rs01 + rs12 * rs12 + 2 * as * cd) / fmaxf(1 + as * as + 2 * as * cd, 1e-6f);
        float Rp = (rp01 * rp01 + rp12 * rp12 + 2 * ap * cd) / fmaxf(1 + ap * ap + 2 * ap * cd, 1e-6f);
        float Rk = 0.5f * (Rs + Rp);
        R.x += TF_RGB[0][k] * Rk; R.y += TF_RGB[1][k] * Rk; R.z += TF_RGB[2][k] * Rk;
    }
    return v3sat(R);
}
static v3 film_dielectric(float c0, float n0, float n1, float n2, float d_nm) {
    c0 = sat(c0);
    float s2 = 1 - c0 * c0, s1sq = s2 * sp_sqr(n0 / n1), s2sq = s2 * sp_sqr(n0 / n2);
    if (s2sq >= 1) return V3(1, 1, 1);                                   /* total internal reflection */
    if (s1sq >= 1) return v3s(fresnel_dielectric(c0, n2 / n0));          /* evanescent in the film: ignore it */
    float c1 = sqrtf(1 - s1sq), c2 = sqrtf(1 - s2sq);
    float rs12 = (n1 * c1 - n2 * c2) / (n1 * c1 + n2 * c2), rp12 = (n2 * c1 - n1 * c2) / (n2 * c1 + n1 * c2);
    return airy(c0, n0, n1, c1, d_nm, v3s(rs12), v3s(rp12), 1);
}
static inline float fms_factor(float Favg, float Eavg) { return Favg * Favg * Eavg / fmaxf(1 - Favg * (1 - Eavg), 1e-4f); }
static inline v3 fms_factor3(v3 F, float Eavg) { return V3(fms_factor(F.x, Eavg), fms_factor(F.y, Eavg), fms_factor(F.z, Eavg)); }

/* ---- per-shading-point context ---- */
typedef struct {
    v3 n, t, b, wo;                  /* shading frame (t = brushing direction) and local wo */
    float ax, ay, a, ac;             /* GGX alphas, a = sqrt(ax*ay), ac = clearcoat alpha */
    float lam_o, lam_oc;             /* Smith Lambda(wo) for base and coat */
    float m, wd, wg;                 /* lobe mix: metal, opaque dielectric, glass */
    v3 base, f0m, f82a;              /* metal Fresnel */
    float f0d; v3 sd;                /* dielectric Schlick F0 and scale (specular * specular_tint) */
    v3 F0d_eff;                      /* dielectric F0 including the film */
    float film, film_ior, ior, eta;  /* film thickness (nm, 0 = none); eta = n_t/n_i for the glass interface */
    int front, thin, glass_delta, glass_nee;
    Alb alb; float E_o, E_avg;       /* directional albedo of the white specular lobe at wo, and its average */
    v3 Fms, Fms_d;                   /* multiple-scattering colour (all lobes) and its dielectric part */
    v3 diff;                         /* base * wd * (1-subsurface)/pi * (1-Es(mu_o))/(1-Es_avg) */
    v3 one_minus_Es_o;
    float cc, acoat_o;               /* clearcoat weight and base attenuation at wo */
    float sh, sh_k, sh_c, sh_q, S_o, ash_o; v3 sh_col;
    v3 glass_tint;
    float p_diff, p_spec, p_coat, p_glass, p_ms;
} Ctx;

static v3 metal_fresnel_raw(const Ctx *c, float u) {
    u = sat(u); float m5 = pow5(1 - u), e = u * m5 * (1 - u);
    return v3sat(V3(c->f0m.x + (1 - c->f0m.x) * m5 - c->f82a.x * e, c->f0m.y + (1 - c->f0m.y) * m5 - c->f82a.y * e, c->f0m.z + (1 - c->f0m.z) * m5 - c->f82a.z * e));
}
static v3 metal_fresnel(const Ctx *c, float u) {
    if (c->film <= 0) return metal_fresnel_raw(c, u);
    u = sat(u);
    float c1 = sqrtf(fmaxf(1 - (1 - u * u) / (c->film_ior * c->film_ior), 0.0f));
    v3 Rm = metal_fresnel_raw(c, c1), r = V3(sqrtf(Rm.x), sqrtf(Rm.y), sqrtf(Rm.z));
    return airy(u, 1.0f, c->film_ior, c1, c->film, v3neg(r), r, 0);
}
static v3 dielectric_fresnel(const Ctx *c, float u) { /* opaque dielectric: Schlick, or film over the substrate */
    v3 F = c->film > 0 ? film_dielectric(u, 1.0f, c->film_ior, c->ior, c->film) : v3s(c->f0d + (1 - c->f0d) * pow5(1 - sat(u)));
    return v3sat(v3mul(F, c->sd));
}
static v3 glass_fresnel(const Ctx *c, float u) {
    v3 F;
    if (c->film > 0) F = c->front ? film_dielectric(u, 1.0f, c->film_ior, c->ior, c->film) : film_dielectric(u, c->ior, c->film_ior, 1.0f, c->film);
    else F = v3s(fresnel_dielectric(u, c->eta));
    if (c->thin) F = V3(2 * F.x / (1 + F.x), 2 * F.y / (1 + F.y), 2 * F.z / (1 + F.z)); /* both faces of a pane, all inter-reflections */
    return F;
}
static v3 spec_fresnel(const Ctx *c, float oh) {
    v3 F = V3(0, 0, 0);
    if (c->m > 0) F = v3scale(metal_fresnel(c, oh), c->m);
    if (c->wd > 0 && v3maxc(c->sd) > 0) F = v3madd(F, dielectric_fresnel(c, oh), c->wd);
    if (c->glass_nee) F = v3madd(F, glass_fresnel(c, oh), c->wg);
    return F;
}
/* directional albedo of the opaque-dielectric specular layer (single + multiple scattering) at cosine mu */
static v3 dielectric_albedo(const Ctx *c, const Alb *al, float mu) {
    v3 e;
    if (c->film > 0) { /* no Schlick shape under a film: evaluate the film Fresnel at the lobe's effective half-angle cosine */
        float E = al->A + al->B, ce = 1 - powf(sat(al->B / fmaxf(E, 1e-6f)), 0.2f);
        e = v3scale(dielectric_fresnel(c, ce), E);
    } else e = v3sat(v3mul(c->sd, v3add(v3scale(c->F0d_eff, al->A), v3s(al->B))));
    return v3sat(v3add(e, v3scale(c->Fms_d, al->omE)));
}
static inline float coat_fresnel(float u) { return 0.04f + 0.96f * pow5(1 - sat(u)); }

static int setup_full(const MatSample *ms, const Hit *hit, Ctx *c) {
    c->n = ms->N;
    float no = v3dot(hit->wo, c->n);
    if (!(no > 1e-5f)) return 0;
    float aniso = sp_clamp(ms->anisotropy, -1, 1);
    v3 t = V3(0, 0, 0); int have_t = 0;
    if (aniso != 0) { t = v3madd(ms->aniso_dir, c->n, -v3dot(ms->aniso_dir, c->n)); float l2 = v3dot(t, t); if (l2 > 1e-8f && l2 < 1e30f) { t = v3scale(t, 1.0f / sqrtf(l2)); have_t = 1; } }
    if (have_t) { c->t = t; c->b = v3cross(c->n, t); } else sp_onb(c->n, &c->t, &c->b);
    c->wo = V3(v3dot(hit->wo, c->t), v3dot(hit->wo, c->b), no);
    float rough = sat(ms->roughness), a = fmaxf(rough * rough, ALPHA_MIN);
    c->ax = c->ay = a;
    if (have_t) { float asp = sqrtf(1 - 0.9f * fabsf(aniso)); float al = fminf(a / asp, 1.0f), as = fmaxf(a * asp, ALPHA_MIN);
        if (aniso > 0) { c->ax = al; c->ay = as; } else { c->ax = as; c->ay = al; } } /* > 0: highlight stretched across the brushing direction */
    c->a = sqrtf(c->ax * c->ay);
    c->ac = fmaxf(sp_sqr(sat(ms->clearcoat_roughness)), ALPHA_MIN);
    c->lam_o = ggx_lambda(c->wo, c->ax, c->ay); c->lam_oc = ggx_lambda(c->wo, c->ac, c->ac);
    c->base = v3sat(ms->base);
    c->m = sat(ms->metallic);
    float tr = sat(ms->transmission);
    c->wd = (1 - c->m) * (1 - tr); c->wg = (1 - c->m) * tr;
    c->ior = sp_clamp(ms->ior, 1.0f, 5.0f);
    c->front = hit->front; c->thin = ms->thin_walled != 0;
    c->eta = (c->front || c->thin) ? c->ior : 1.0f / c->ior;
    c->film = sp_clamp(ms->thin_film, 0.0f, 20000.0f); c->film_ior = sp_clamp(ms->thin_film_ior, 1.0f, 5.0f);
    if (c->film < 0.5f) c->film = 0;
    c->glass_delta = rough < GLASS_DELTA_ROUGHNESS;
    c->glass_nee = c->wg > 0 && !c->glass_delta && c->front;
    c->glass_tint = c->thin ? c->base : V3(sqrtf(c->base.x), sqrtf(c->base.y), sqrtf(c->base.z));
    /* Fresnel parameters */
    c->f0m = c->base;
    v3 et = v3sat(ms->specular_tint);
    c->f82a = V3((c->f0m.x + (1 - c->f0m.x) * 0.46266f) * (1 - et.x) / 0.056653f, (c->f0m.y + (1 - c->f0m.y) * 0.46266f) * (1 - et.y) / 0.056653f,
                 (c->f0m.z + (1 - c->f0m.z) * 0.46266f) * (1 - et.z) / 0.056653f);
    c->f0d = sp_sqr((c->ior - 1) / (c->ior + 1));
    c->sd = v3scale(v3max(ms->specular_tint, V3(0, 0, 0)), sp_clamp(ms->specular, 0.0f, 25.0f));
    /* albedo bookkeeping */
    c->alb = alb_lookup(no, c->a);
    c->E_o = 1 - c->alb.omE; c->E_avg = 1 - c->alb.omEavg;
    v3 es_o = V3(0, 0, 0), es_avg = V3(0, 0, 0); c->Fms = V3(0, 0, 0); c->Fms_d = V3(0, 0, 0); c->F0d_eff = V3(0, 0, 0);
    float e_spec = 0;
    if (c->m > 0) {
        v3 f0 = c->film > 0 ? metal_fresnel(c, 1.0f) : c->f0m;
        v3 favg = v3sat(v3sub(v3add(f0, v3scale(v3one_minus(f0), 1.0f / 21)), v3scale(c->f82a, c->film > 0 ? 0.0f : 1.0f / 126)));
        c->Fms = v3scale(fms_factor3(favg, c->E_avg), c->m);
        e_spec += c->m * v3maxc(v3add(v3scale(f0, c->alb.A), v3s(c->alb.B)));
    }
    if (c->wd > 0 && v3maxc(c->sd) > 0) {
        c->F0d_eff = c->film > 0 ? film_dielectric(1.0f, 1.0f, c->film_ior, c->ior, c->film) : v3s(c->f0d);
        v3 favg = v3sat(v3mul(c->sd, v3add(c->F0d_eff, v3scale(v3one_minus(c->F0d_eff), 1.0f / 21))));
        v3 fms = fms_factor3(favg, c->E_avg);
        c->Fms_d = fms; c->Fms = v3madd(c->Fms, fms, c->wd);
        es_o = dielectric_albedo(c, &c->alb, no);
        if (c->film > 0) { /* cosine-weighted mean by 3-point Gauss quadrature */
            static const float gm[3] = {0.112702f, 0.5f, 0.887298f}, gw[3] = {5.0f / 18, 8.0f / 18, 5.0f / 18};
            for (int k = 0; k < 3; k++) { Alb ak = alb_lookup(gm[k], c->a); es_avg = v3madd(es_avg, dielectric_albedo(c, &ak, gm[k]), 2 * gm[k] * gw[k]); }
        } else es_avg = v3add(v3sat(v3mul(c->sd, v3add(v3scale(c->F0d_eff, c->alb.Aavg), v3s(c->alb.Bavg)))), v3scale(fms, 1 - c->E_avg));
        es_avg = v3sat(es_avg);
        e_spec += c->wd * v3maxc(es_o);
    }
    float e_glass = c->wg;
    if (c->glass_nee) { /* Fresnel at the lobe's effective half-angle cosine (not at mu_o: rough facets see grazing rays far less obliquely) */
        float E = c->alb.A + c->alb.B, ce = 1 - powf(sat(c->alb.B / fmaxf(E, 1e-6f)), 0.2f), fg = v3maxc(glass_fresnel(c, ce));
        e_spec += c->wg * fg * E; e_glass *= fmaxf(1 - fg, 0.15f);
    }
    if (c->alb.omEavg < 1e-5f) { c->Fms = V3(0, 0, 0); c->Fms_d = V3(0, 0, 0); }
    float e_ms = v3maxc(c->Fms) * (1 - c->E_o);
    if (c->m > 0) e_spec += e_ms * 1.0f; /* dielectric part already inside es_o; small double count is harmless (selection only) */
    c->p_ms = e_spec > 1e-6f ? sp_clamp(e_ms / e_spec, 0.0f, 0.9f) : 0;
    c->one_minus_Es_o = v3one_minus(es_o);
    float ss = sat(ms->subsurface);
    v3 dk = v3scale(c->base, c->wd * (1 - ss) * SP_INV_PI);
    c->diff = V3(dk.x * (1 - es_o.x) / fmaxf(1 - es_avg.x, 1e-3f), dk.y * (1 - es_o.y) / fmaxf(1 - es_avg.y, 1e-3f), dk.z * (1 - es_o.z) / fmaxf(1 - es_avg.z, 1e-3f));
    /* coat + sheen */
    c->cc = sat(ms->clearcoat); c->acoat_o = 1 - c->cc * coat_fresnel(no);
    c->sh = sat(ms->sheen); c->sh_col = v3sat(ms->sheen_tint); c->ash_o = 1; c->S_o = 0; c->sh_k = c->sh_c = c->sh_q = 0;
    if (c->sh > 0) {
        c->sh_k = sp_mix(7.0f, 1.5f, sat(ms->sheen_roughness)); c->sh_q = 2.0f / ((c->sh_k + 1) * (c->sh_k + 2)); c->sh_c = 2.0f / (1 + c->sh_q);
        c->S_o = powf(1 - sat(no), c->sh_k); c->ash_o = 1 - c->sh * c->sh_c * (c->S_o + c->sh_q) * 0.5f;
    }
    /* lobe selection (depends on wo only; max component, not luminance, so saturated colours keep bounded weights) */
    float att = c->ash_o * c->acoat_o;
    float e_diff = c->wd * (1 - ss) * v3maxc(v3mul(c->base, c->one_minus_Es_o)) * att + (1 - c->ash_o) * v3maxc(c->sh_col);
    e_spec *= att; e_glass *= att;
    float e_coat = c->cc * coat_fresnel(no) * c->ash_o;
    if (c->sh > 0) e_diff = fmaxf(e_diff, 0.1f * c->sh * v3maxc(c->sh_col) * (e_spec + e_coat + e_glass)); /* sheen peaks where its albedo at wo is low */
    if (e_spec > 0) e_spec = fmaxf(e_spec, 0.1f * (e_diff + e_coat + e_glass));
    if (e_coat > 0) e_coat = fmaxf(e_coat, 0.1f * (e_diff + e_spec + e_glass));
    float s = e_diff + e_spec + e_coat + e_glass;
    if (!(s > 1e-8f)) { c->p_diff = 1; c->p_spec = c->p_coat = c->p_glass = 0; return 1; }
    c->p_diff = e_diff / s; c->p_spec = e_spec / s; c->p_coat = e_coat / s; c->p_glass = e_glass / s;
    return 1;
}

/* setup() depends only on the material sample, the outgoing direction and the side that was hit. A path vertex calls it
 * at least twice with the same inputs (light sampling, then BSDF sampling; four more for a shadow catcher), and it is
 * about 8 % of a render: keep the last result per thread. A byte comparison can only miss, never match wrongly. */
static int setup(const MatSample *ms, const Hit *hit, Ctx *c) {
    static _Thread_local struct { MatSample ms; v3 wo; int front, valid, ok; Ctx c; } k;
    if (k.valid && k.front == hit->front && !memcmp(&k.wo, &hit->wo, sizeof(v3)) && !memcmp(&k.ms, ms, sizeof *ms)) {
        if (k.ok) *c = k.c;
        return k.ok;
    }
    int ok = setup_full(ms, hit, c);
    k.ms = *ms; k.wo = hit->wo; k.front = hit->front; k.ok = ok; k.valid = 1;
    if (ok) k.c = *c;
    return ok;
}

/* f*cos and pdf for a reflection direction in the local frame (wi.z > 0) */
static v3 eval_local(const Ctx *c, v3 wi, float *pdf_out) {
    const v3 wo = c->wo; float no = wo.z, ni = wi.z;
    *pdf_out = 0;
    v3 h = v3add(wo, wi); float hl = v3len(h);
    if (hl < 1e-6f || ni <= 1e-6f) return V3(0, 0, 0);
    h = v3scale(h, 1.0f / hl);
    float oh = v3dot(wo, h);
    if (oh <= 0 || h.z <= 0) return V3(0, 0, 0);
    Alb ai = alb_lookup(ni, c->a);
    v3 f = V3(0, 0, 0); float ash_i = 1;
    if (c->sh > 0) {
        float S_i = powf(1 - sat(ni), c->sh_k); ash_i = 1 - c->sh * c->sh_c * (S_i + c->sh_q) * 0.5f;
        f = v3scale(c->sh_col, c->sh * c->sh_c * (c->S_o + S_i) * 0.5f * SP_INV_PI * ni);
    }
    float pdf = c->p_diff * ni * SP_INV_PI;
    /* base: single-scattering GGX */
    v3 bs = V3(0, 0, 0);
    if (c->p_spec > 0) {
        float D = ggx_d(h, c->ax, c->ay), li = ggx_lambda(wi, c->ax, c->ay);
        float G2 = 1.0f / (1 + c->lam_o + li), G1 = 1.0f / (1 + c->lam_o);
        bs = v3scale(spec_fresnel(c, oh), D * G2 / (4 * no));
        /* multiple scattering (Kulla-Conty), cosine-shaped */
        float pms = ai.omE * ni / (SP_PI * fmaxf(ai.omEavg, 1e-6f)); /* normalised lobe shape = its own sampling pdf */
        bs = v3madd(bs, c->Fms, c->alb.omE * pms);
        pdf += c->p_spec * ((1 - c->p_ms) * G1 * D / (4 * no) + c->p_ms * pms);
    }
    /* diffuse, coupled to the dielectric specular albedo */
    if (c->wd > 0) {
        v3 es_i = V3(0, 0, 0);
        if (v3maxc(c->sd) > 0) es_i = dielectric_albedo(c, &ai, ni);
        bs = v3add(bs, v3scale(v3mul(c->diff, v3one_minus(es_i)), ni));
    }
    float acoat_i = 1 - c->cc * coat_fresnel(ni);
    bs = v3scale(bs, c->acoat_o * acoat_i);
    if (c->cc > 0) {
        float Dc = ggx_d(h, c->ac, c->ac), lic = ggx_lambda(wi, c->ac, c->ac);
        bs = v3add(bs, v3s(c->cc * coat_fresnel(oh) * Dc / (4 * no * (1 + c->lam_oc + lic))));
        pdf += c->p_coat * Dc / (4 * no * (1 + c->lam_oc));
    }
    f = v3add(f, v3scale(bs, c->ash_o * ash_i));
    if (!v3finite(f) || !isfinite(pdf) || pdf <= 0) return V3(0, 0, 0);
    *pdf_out = pdf;
    return v3max(f, V3(0, 0, 0));
}

v3 sp_bsdf_eval(const MatSample *ms, const Hit *hit, v3 wi, float *pdf) {
    Ctx c; *pdf = 0;
    if (!setup(ms, hit, &c)) return V3(0, 0, 0);
    float ni = v3dot(wi, c.n);
    if (ni <= 0 || v3dot(wi, hit->Ng) * v3dot(hit->wo, hit->Ng) <= 0) return V3(0, 0, 0); /* reflection side only: refraction is sampled-only */
    return eval_local(&c, V3(v3dot(wi, c.t), v3dot(wi, c.b), ni), pdf);
}

/* dielectric interface. u in [0,1) picks reflect/refract. */
static int sample_glass(const Ctx *c, const Hit *hit, float u, float u1, float u2, BsdfSample *out) {
    const v3 wo = c->wo;
    v3 h = c->glass_delta ? V3(0, 0, 1) : sample_vndf(wo, c->ax, c->ay, u1, u2);
    float oh = v3dot(wo, h);
    if (oh <= 1e-6f) return 0;
    v3 F = glass_fresnel(c, oh);
    float pr = c->glass_nee ? 0.0f : sat(v3avg(F));
    float sint2 = c->thin ? 0.0f : (1 - oh * oh) / (c->eta * c->eta);
    if (sint2 >= 1) pr = 1;
    float sgn_o = v3dot(hit->wo, hit->Ng) >= 0 ? 1.0f : -1.0f;
    v3 w, wil; int flags = SP_LOBE_SPECULAR;
    if (u < pr) {
        wil = v3sub(v3scale(h, 2 * oh), wo);
        if (wil.z <= 1e-6f) wil.z = fmaxf(-wil.z, 1e-4f); /* facet reflection below the horizon: bounce it back out */
        w = v3scale(F, 1.0f / pr);
    } else {
        if (c->thin) { v3 r = v3sub(v3scale(h, 2 * oh), wo); wil = V3(r.x, r.y, -fabsf(r.z)); }
        else { float cost = sqrtf(fmaxf(1 - sint2, 0.0f)); wil = v3norm(v3add(v3scale(wo, -1.0f / c->eta), v3scale(h, oh / c->eta - cost))); }
        if (wil.z >= -1e-6f) wil.z = fminf(-wil.z, -1e-4f);
        w = v3scale(v3mul(v3one_minus(F), c->glass_tint), 1.0f / (1 - pr));
        if (SP_GLASS_RADIANCE_SCALE && !c->thin) w = v3scale(w, 1.0f / (c->eta * c->eta));
        flags |= SP_LOBE_TRANSMIT;
    }
    v3 wi = v3norm(sp_to_world(wil, c->t, c->b, c->n));
    /* a bumped shading normal may push the direction through the geometric surface: mirror it back, keeps the energy */
    float want = (flags & SP_LOBE_TRANSMIT) ? -sgn_o : sgn_o, g = v3dot(wi, hit->Ng);
    if (g * want <= 0) { wi = v3norm(v3madd(wi, hit->Ng, -2 * g)); if (v3dot(wi, hit->Ng) * want <= 0) return 0; }
    out->wi = wi; out->flags = flags; out->pdf = 1e6f;
    out->weight = v3scale(w, c->wg * c->ash_o * c->acoat_o / c->p_glass);
    return v3finite(out->weight) && v3maxc(out->weight) > 0;
}

int sp_bsdf_sample(const MatSample *ms, const Hit *hit, RNG *rng, BsdfSample *out) {
    Ctx c;
    if (!setup(ms, hit, &c)) return 0;
    float u = rnd(rng), u1 = rnd(rng), u2 = rnd(rng);
    if (u < c.p_glass) return sample_glass(&c, hit, u / c.p_glass, u1, u2, out);
    u -= c.p_glass;
    v3 wil; int flags;
    if (u < c.p_diff) { wil = sp_sample_cos_hemi(u1, u2); flags = SP_LOBE_DIFFUSE; }
    else if (u < c.p_diff + c.p_spec) {
        float us = (u - c.p_diff) / c.p_spec;
        if (us < c.p_ms) { float mu = sample_ms_mu(c.a, u1), sn = sqrtf(fmaxf(1 - mu * mu, 0.0f)); wil = V3(sn * cosf(2 * SP_PI * u2), sn * sinf(2 * SP_PI * u2), mu); }
        else { v3 h = sample_vndf(c.wo, c.ax, c.ay, u1, u2); wil = v3sub(v3scale(h, 2 * v3dot(c.wo, h)), c.wo); }
        flags = SP_LOBE_GLOSSY;
    } else { v3 h = sample_vndf(c.wo, c.ac, c.ac, u1, u2); wil = v3sub(v3scale(h, 2 * v3dot(c.wo, h)), c.wo); flags = SP_LOBE_GLOSSY; }
    if (wil.z <= 1e-6f) return 0;
    v3 wi = v3norm(sp_to_world(wil, c.t, c.b, c.n));
    if (v3dot(wi, hit->Ng) * v3dot(hit->wo, hit->Ng) <= 0) return 0;
    float pdf; v3 f = eval_local(&c, wil, &pdf);
    if (pdf <= 1e-12f || v3maxc(f) <= 0) return 0;
    out->wi = wi; out->pdf = pdf; out->flags = flags; out->weight = v3scale(f, 1.0f / pdf);
    return v3finite(out->weight);
}

/* ---------------------------------------------------------------------------------------------------------------
 * Subsurface scattering: Christensen-Burley normalized diffusion, sampled with one probe ray.
 *   R_c(r) = A_c (e^{-r/d} + e^{-r/(3d)}) / (8 pi d r),  d = 0.25 sss_radius_c / s,  s = 1.85 - A + 7|A - 0.8|^3  (A = base colour)
 * The 0.25 makes sss_radius the distance over which light visibly bleeds (mean exit distance = 2.5 d ~ 0.6 sss_radius, 95 % of
 * the light leaves within ~2 sss_radius); with d = radius the profile tail is so long that a few mm wash out a whole bust.
 * A radius is drawn from the profile of a random colour channel, placed on a disk perpendicular to a random axis of the
 * entry frame (normal 0.6, each tangent 0.2) and a probe ray is shot through the sphere of radius Rmax = 10 d_max around
 * the entry point. Every intersection with the SAME object inside that sphere is a candidate exit; each is weighted with
 * the multiple-importance pdf over the 3 axes x 3 channels (so the weight of a candidate is bounded by 15 * albedo and
 * typically ~albedo), and one is kept by weighted reservoir selection (final weight clamped to 6). Cost: one probe = 1-3 short BVH traversals, no
 * volumetric steps. Thin features (ears, drapery edges) pick up exits on their far side, which is where the
 * translucency under back light comes from.
 * Always returns 1 for a valid material: when diffusion cannot run (zero radius, particle hit) the exit is the entry
 * point with the plain diffuse colour, and when the probe finds nothing the weight is zero (that IS the estimate).
 * Returning 0 would make the integrator count the specular lobe twice. */
#define SSS_MAX_HITS 8
#define SSS_RMAX 10.0f
#define SSS_WEIGHT_CLAMP 6.0f /* a single candidate on a flat surface weighs at most 4.5 * albedo */
#define SSS_RADIUS_SCALE 0.25f

static inline float burley_cdf(float x) { return 1 - 0.25f * expf(-x) - 0.75f * expf(-x * (1.0f / 3)); }
static inline float burley_pdf(float r, float d, float inv_norm) { /* per unit area on the disk, truncated at Rmax */
    return (expf(-r / d) + expf(-r / (3 * d))) / (8 * SP_PI * d * r) * inv_norm;
}

int sp_sss_sample(const Scene *sc, Hit *hit, const MatSample *ms, RNG *rng, v3 *weight) {
    Ctx c; *weight = V3(0, 0, 0);
    if (!setup(ms, hit, &c)) return 1;
    /* colour of the diffuse layer seen from wo: entry Fresnel/coat/sheen exactly, exit side by its hemispherical mean */
    float exit_att = 1 - c.cc * (0.04f + 0.96f / 21);
    if (c.sh > 0) exit_att *= 1 - c.sh * c.sh_c * (2.0f / ((c.sh_k + 1) * (c.sh_k + 2)) + c.sh_q) * 0.5f;
    v3 col = v3scale(v3mul(c.base, c.one_minus_Es_o), c.ash_o * c.acoat_o * exit_att);
    float sgn = hit->front ? 1.0f : -1.0f;
    v3 ne = v3scale(hit->Ns, sgn), nge = v3scale(hit->Ng, sgn);
    v3 dN = v3sub(ms->N, ne); /* bump perturbation at the entry, carried over to nearby exits so carved detail survives */
    /* per-channel shape */
    float d[3], inv_norm[3], A[3] = {c.base.x, c.base.y, c.base.z}, mfp[3] = {ms->sss_radius.x, ms->sss_radius.y, ms->sss_radius.z}, dmax = 0;
    for (int k = 0; k < 3; k++) {
        float a = sp_clamp(A[k], 0.0f, 1.0f), s = 1.85f - a + 7 * fabsf(a - 0.8f) * sp_sqr(a - 0.8f);
        d[k] = (mfp[k] > 0 && mfp[k] < 1e6f) ? SSS_RADIUS_SCALE * mfp[k] / s : 0; if (d[k] > dmax) dmax = d[k];
    }
    if (!(dmax > 1e-7f) || hit->tri < 0 || !sc) { /* no diffusion possible: local diffuse */
        hit->Ng = nge; hit->Ns = v3dot(ms->N, nge) > 0 ? ms->N : ne; *weight = col; return 1;
    }
    float Rmax = SSS_RMAX * dmax, rmin = 1e-5f * dmax;
    for (int k = 0; k < 3; k++) { d[k] = fmaxf(d[k], 0.02f * dmax); inv_norm[k] = 1.0f / burley_cdf(Rmax / d[k]); }
    /* sample channel, radius (exact inversion of the truncated two-exponential mixture), axis */
    float uc = rnd(rng) * 3; int ch = (int)uc; if (ch > 2) ch = 2; uc -= ch;
    float dd = d[ch], q1 = 0.25f * (1 - expf(-Rmax / dd)), q3 = 0.75f * (1 - expf(-Rmax / (3 * dd)));
    float sig = uc * (q1 + q3) < q1 ? dd : 3 * dd, ur = rnd(rng);
    float r = -sig * logf(fmaxf(1 - ur * (1 - expf(-Rmax / sig)), 1e-12f));
    r = sp_clamp(r, rmin, Rmax * 0.9999f);
    float phi = 2 * SP_PI * rnd(rng), ua = rnd(rng);
    v3 T, B; sp_onb(ne, &T, &B);
    v3 axes[3] = {ne, T, B}; static const float pax[3] = {0.6f, 0.2f, 0.2f};
    int ax = ua < 0.6f ? 0 : (ua < 0.8f ? 1 : 2);
    v3 U = axes[(ax + 1) % 3], V = axes[(ax + 2) % 3];
    float hh = sqrtf(fmaxf(Rmax * Rmax - r * r, 0.0f));
    Ray pr; pr.d = v3neg(axes[ax]);
    pr.o = v3add(v3add(hit->P, v3scale(U, r * cosf(phi))), v3add(v3scale(V, r * sinf(phi)), v3scale(axes[ax], hh)));
    pr.tmin = 0; pr.tmax = 2 * hh;
    /* gather candidate exits */
    int nh = 0; float ht[SSS_MAX_HITS], hb[SSS_MAX_HITS][2]; int htri[SSS_MAX_HITS]; v3 hw[SSS_MAX_HITS]; float wsum = 0, wfront = 0, wback = 0;
    for (int it = 0; it < 2 * SSS_MAX_HITS && nh < SSS_MAX_HITS; it++) {
        Hit ph;
        if (!sp_intersect(sc, &pr, &ph)) break;
        pr.tmin = ph.t * (1 + 1e-5f) + 1e-7f + 1e-6f * Rmax;
        if (ph.tri < 0 || sc->tri_obj[ph.tri] != hit->obj) continue;
        v3 dP = v3sub(v3madd(pr.o, pr.d, ph.t), hit->P); float r3sq = v3dot(dP, dP);
        if (r3sq >= Rmax * Rmax) continue;
        v3 ng = sc->tri_ng[ph.tri];
        float r3 = fmaxf(sqrtf(r3sq), rmin), pdf = 0;
        for (int k = 0; k < 3; k++) {
            float hk = v3dot(dP, axes[k]), rk = fmaxf(sqrtf(fmaxf(r3sq - hk * hk, 0.0f)), rmin), cosk = fabsf(v3dot(ng, axes[k]));
            pdf += pax[k] * cosk * (burley_pdf(rk, d[0], inv_norm[0]) + burley_pdf(rk, d[1], inv_norm[1]) + burley_pdf(rk, d[2], inv_norm[2])) * (1.0f / 3);
        }
        if (!(pdf > 1e-30f) || !isfinite(pdf)) continue;
        v3 w = V3(col.x * burley_pdf(r3, d[0], inv_norm[0]) / pdf, col.y * burley_pdf(r3, d[1], inv_norm[1]) / pdf, col.z * burley_pdf(r3, d[2], inv_norm[2]) / pdf);
        float wm = v3maxc(w);
        if (!(wm > 0) || !v3finite(w)) continue;
        ht[nh] = ph.t; hb[nh][0] = ph.bu; hb[nh][1] = ph.bv; htri[nh] = ph.tri; hw[nh] = w; wsum += wm; nh++;
        if (v3dot(ng, ne) * sgn > 0) wfront += wm; else wback += wm; /* same sheet as the entry, or the far side of a thin part */
    }
    if (nh == 0) return 1; /* weight 0: the probe left the object (counted by the estimator, not an error) */
    float us = rnd(rng) * wsum; int pick = nh - 1; float acc = 0;
    for (int i = 0; i < nh; i++) { acc += v3maxc(hw[i]); if (us < acc) { pick = i; break; } }
    /* Plain estimator: sum of all candidates (reservoir pick, weight * wsum / w_pick). The diffusion profile assumes a
       half-space, so in a thin part the far side would collect a second helping of energy; when a probe finds far-side
       candidates (normal facing away from the entry normal) the total is scaled back to what the near side alone
       collects, i.e. the near side shares its energy with the far side: no energy gain, back-lit thin parts still glow. */
    v3 w = v3scale(hw[pick], wsum / v3maxc(hw[pick]));
    if (wback > 0 && wfront > 0) w = v3scale(w, wfront / (wfront + wback));
    float wm = v3maxc(w); if (wm > SSS_WEIGHT_CLAMP) w = v3scale(w, SSS_WEIGHT_CLAMP / wm);
    Hit ex = *hit; ex.t = ht[pick]; ex.tri = htri[pick]; ex.bu = hb[pick][0]; ex.bv = hb[pick][1];
    sp_hit_finish(sc, &pr, &ex);
    ex.Ng = v3scale(ex.Ng, sgn); ex.Ns = v3scale(ex.Ns, sgn);
    float align = v3dot(ex.Ns, ne);
    if (align > 0 && v3dot(dN, dN) > 1e-8f) { v3 nb = v3norm(v3madd(ex.Ns, dN, align)); if (v3dot(nb, ex.Ng) > 0.05f) ex.Ns = nb; }
    ex.depth = hit->depth; ex.footprint = hit->footprint; ex.front = 1;
    *hit = ex; *weight = w;
    return 1;
}
