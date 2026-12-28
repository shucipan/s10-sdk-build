// Pure, offline differential test. No node, robot, socket, or actuator.
// stdout is the binary stream of all 16x5 command matrices for cmp(1).
#include <cmath>
#include <cstdio>
#include <cstring>
#include <unordered_map>
#include "s10_policy_runner.hpp"

int main(int argc, char **argv) {
    if (argc != 3 || (std::strcmp(argv[2], "defaults") && std::strcmp(argv[2], "probe"))) {
        std::fprintf(stderr, "usage: policy_trace policy.onnx defaults|probe\n");
        return 2;
    }
    const bool edited = !std::strcmp(argv[2], "probe");
    const float normal[2][4] = {{80.f, 80.f, 80.f, 0.f}, {2.f, 2.f, 2.f, .8f}};
    const float probe[2][4] = {{81.f, 82.f, 83.f, 0.f}, {2.25f, 2.5f, 2.75f, .85f}};
    const auto &gains = edited ? probe : normal;

    S10PolicyRunner runner("s10_policy", argv[1]);
    for (int episode = 0; episode < 2; ++episode) {
        types::RobotBasicState state;
        types::UserCommand cmd{};
        runner.OnEnter();
        for (int k = 0; k <= 151; ++k) {
            if (episode) {
                cmd.forward_vel_scale = (k % 9 - 4) * .0625f;
                cmd.side_vel_scale = -.125f;
                cmd.turnning_vel_scale = .25f;
                state.base_omega << .02f, -.03f, .001f * k;
                state.base_rot_mat = RpyToRm(types::Vec3f(.01f, -.09f, .004f * k));
                for (int i = 0; i < 16; ++i) {
                    state.joint_pos(i) = ((i + k) % 31 - 15) * .015625f;
                    state.joint_vel(i) = ((i * 3 + k) % 45 - 22) * .03125f;
                }
            }
            auto action = runner.getRobotAction(state, cmd);
            const auto m = action.ConvertToMat();
            if (m.rows() != 16 || m.cols() != 5 || !m.allFinite()) return 3;
            const float ratio = k / 150.f;
            const float p = k < 150 ? float(.2 + .8 * ratio) : 1.f;
            const float d = k < 150 ? 1.5f : 1.f;
            for (int i = 0; i < 16; ++i) {
                if (std::abs(m(i,0) - gains[0][i % 4] * p) > 2e-5f ||
                    std::abs(m(i,2) - gains[1][i % 4] * d) > 2e-6f ||
                    m(i,4) != 0.f) {
                    std::fprintf(stderr, "episode %d frame %d joint %d: kp=%f kd=%f\n",
                                 episode, k, i, m(i,0), m(i,2));
                    return 4;
                }
            }
            if (!episode && (k == 0 || k == 149 || k == 150)) {
                std::fprintf(stderr, "%s frame %d kp[0]=%g kd[0]=%g kd[3]=%g\n",
                             argv[2], k, m(0,0), m(0,2), m(3,2));
            }
            if (std::fwrite(m.data(), sizeof(float), m.size(), stdout) != size_t(m.size())) return 5;
        }
    }
    return std::fflush(stdout) != 0;
}
