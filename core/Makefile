# Setpiece core build.  `make` -> ../build/setpiece_core.   Out-of-tree build:  make B=../build/<name>
B ?= ../build
CC ?= gcc
CFLAGS ?= -O3 -march=native -ffast-math -fno-finite-math-only -std=gnu11 -Wall -Wextra -Wno-unused-parameter -Wno-unused-function -pthread
SRC = main.c scene.c mesh.c bvh.c bsdf.c procs.c procs_surface.c procs_organic.c procs_optics.c lights.c volume.c particles.c integrator.c denoise.c post.c film.c third_party/cJSON.c
OBJ = $(patsubst %.c,$(B)/obj/%.o,$(SRC))
$(B)/setpiece_core: $(OBJ)
	$(CC) $(CFLAGS) -o $@ $(OBJ) $(LDLIBS_EXTRA) -lm -pthread
$(B)/obj/%.o: %.c setpiece.h sp_math.h sp_noise.h sp_procs.h sp_neon8.h
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(CFLAGS_EXTRA) -c $< -o $@
clean:
	rm -rf $(B)/obj $(B)/setpiece_core
